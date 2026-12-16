"""Identity-bound SMART JSON temperature fallback for Thermal Assist."""

from concurrent.futures import ThreadPoolExecutor
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess
import time

from .lvs_storage_thermal_system import owned_path


_TOOL_PATHS = (Path('/usr/sbin/smartctl'), Path('/usr/bin/smartctl'), Path('/sbin/smartctl'))
_PROTOCOLS = {'sata': ('sat', 'ATA'), 'sas': ('scsi', 'SCSI'), 'nvme': ('nvme', 'NVMe')}
_TIMEOUT = 2
_POLL_SECONDS = 5
_MAX_AGE = _POLL_SECONDS + _TIMEOUT + 1
_MAX_BACKGROUND_PROBES = 2


def smartctl_path():
    """Resolve the distro executable without trusting the operator's PATH."""
    for path in _TOOL_PATHS:
        try:
            executable = owned_path(path.resolve(strict=True))
            if os.access(executable, os.X_OK):
                return str(executable)
        except (OSError, ValueError):
            continue
    return None


def smartctl_dependency():
    path = smartctl_path()
    return dict(package='smartmontools', available=bool(path), path=path, required=False,
                detail=('SMART temperature fallback available through the trusted Thermal Assist helper.'
                        if path else 'Install the distro smartmontools package for SMART temperature fallback.'))


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _wwn(value):
    if not isinstance(value, str):
        return ''
    value = re.sub(r'^(?:0x|naa\.|eui\.)', '', value.strip().lower())
    return value if re.fullmatch(r'[0-9a-f]{16,32}', value) else ''


def _ata_wwn(payload):
    value = _mapping(payload.get('wwn'))
    parts = [value.get(key) for key in ('naa', 'oui', 'id')]
    if all(type(part) is int and 0 <= part < 16**width
           for part, width in zip(parts, (1, 6, 9))):
        return '{:01x}{:06x}{:09x}'.format(*parts)
    return ''


def _nvme_eui(payload):
    namespaces = payload.get('nvme_namespaces')
    if not isinstance(namespaces, list) or len(namespaces) != 1:
        return ''
    eui = _mapping(_mapping(namespaces[0]).get('eui64'))
    oui, ext_id = eui.get('oui'), eui.get('ext_id')
    if type(oui) is int and type(ext_id) is int and 0 <= oui < 2**24 and 0 <= ext_id < 2**40:
        return f'{oui:06x}{ext_id:010x}' if oui or ext_id else ''
    return ''


def _serial(value):
    return ' '.join(value.split()) if isinstance(value, str) else ''


def _matches_reported_identity(payload, identity, protocol):
    if _mapping(payload.get('device')).get('protocol') != protocol:
        return False
    expected_serial, reported_serial = _serial(identity.get('serial')), _serial(payload.get('serial_number'))
    expected_wwn = _wwn(identity.get('wwn'))
    reported_wwn = (_ata_wwn(payload) if protocol == 'ATA'
                    else _wwn(payload.get('logical_unit_id')) if protocol == 'SCSI' else
                    _nvme_eui(payload) if str(identity.get('wwn', '')).lower().startswith('eui.') else '')
    for expected, actual in ((expected_serial, reported_serial), (expected_wwn, reported_wwn)):
        if expected and actual and expected != actual:
            return False
    return bool((expected_serial and expected_serial == reported_serial) or
                (expected_wwn and expected_wwn == reported_wwn))


def _endpoint(identity):
    """Bind SMART to the same whole block node and sysfs object LVS selected."""
    path = Path(identity['path'])
    name = identity['name']
    if not isinstance(name, str) or not re.fullmatch(r'(?:sd[a-z]+|nvme\d+n\d+)', name) or path != Path('/dev', name):
        raise ValueError('SMART target is not a canonical physical block endpoint')
    node = path.lstat()
    major, minor = identity['major'], identity['minor']
    sysfs = Path('/sys/dev/block', f'{major}:{minor}').resolve(strict=True)
    if (not stat.S_ISBLK(node.st_mode) or node.st_rdev != os.makedev(major, minor)
            or sysfs != Path(identity['sysfs']) or sysfs.name != name
            or (sysfs / 'partition').exists()):
        raise ValueError('SMART endpoint differs from the selected physical block device')
    if 'node_device' in identity and (node.st_dev, node.st_ino) != (identity['node_device'], identity['node_inode']):
        raise ValueError('SMART endpoint inode differs from the selected physical block device')
    return node.st_dev, node.st_ino, sysfs.stat().st_ino


def _temperature(value):
    # SMART JSON reports Celsius and omits unsupported values. Reject sentinels
    # and malformed data without translating or truncating a plausible sample.
    if type(value) in (int, float) and -128 < value < 255 and math.isfinite(value):
        return value
    return None


def _probe_transport(row):
    transport = row['transport']
    if transport == 'sas':
        # SCSI inquiry distinguishes ATA disks behind a SAS HBA from SAS media.
        try:
            vendor = (Path(row['identity']['sysfs']) / 'device/vendor').read_text().strip()
        except (OSError, KeyError):
            vendor = ''
        if vendor == 'ATA':
            return 'sata'
    return transport


def _empty(status, detail, source='smartctl'):
    return dict(value_c=None, warning_c=None, critical_c=None, low_critical_c=None,
                complete=False, sensor_readings=[], status=status, detail=detail, source=source)


def parse_smart_temperature(payload, returncode, identity, protocol):
    """Parse smartctl's documented JSON fields and exit-status bitmask."""
    header = _mapping(payload.get('smartctl'))
    exit_status = header.get('exit_status')
    if (type(returncode) is not int or not 0 <= returncode <= 255 or type(exit_status) is not int
            or exit_status != returncode):
        return _empty('probe_failed', 'smartctl did not return consistent JSON and process exit status')
    version = payload.get('json_format_version')
    if not isinstance(version, list) or not version or type(version[0]) is not int or version[0] != 1:
        return _empty('probe_failed', 'Unsupported smartctl JSON format')
    if returncode & 1:
        return _empty('probe_failed', 'smartctl rejected its temperature query arguments')
    if returncode & 2:
        messages = header.get('messages')
        diagnostics = ' '.join(str(_mapping(item).get('string', ''))
                               for item in messages if isinstance(item, dict)).lower() if isinstance(messages, list) else ''
        if any(reason in diagnostics for reason in ('permission denied', 'operation not permitted',
                                                     'unsupported', 'not supported')):
            return _empty('unavailable', 'SMART temperature access is unavailable for this device or session')
        return _empty('probe_failed', 'smartctl could not open or identify the selected block device')
    if not _matches_reported_identity(payload, identity, protocol):
        return _empty('identity_mismatch', 'SMART identity or protocol does not match the selected physical device')
    if returncode & 4:
        if _mapping(payload.get('smart_support')).get('available') is False:
            return _empty('unavailable', 'This device does not provide SMART temperature data')
        return _empty('probe_failed', 'A SMART read command failed or its returned data failed validation')

    temperature = _mapping(payload.get('temperature'))
    nvme_log = _mapping(payload.get('nvme_smart_health_information_log')) if protocol == 'NVMe' else {}
    nvme_limits = _mapping(payload.get('nvme_composite_temperature_threshold')) if protocol == 'NVMe' else {}
    warning = _temperature(nvme_limits.get('warning', temperature.get('op_limit_max')))
    critical = _temperature(nvme_limits.get('critical', temperature.get('critical_limit_max', temperature.get('drive_trip'))))
    low_critical = _temperature(temperature.get('op_limit_min'))
    values = [('Composite' if protocol == 'NVMe' else 'Drive',
               temperature.get('current', nvme_log.get('temperature')))]
    extra = nvme_log.get('temperature_sensors')
    if isinstance(extra, list):
        values.extend((f'Sensor {index}', value) for index, value in enumerate(extra, start=1) if value is not None)
    sensors = [dict(path=None, label=label, value_c=_temperature(value), warning_c=warning,
                    critical_c=critical, low_critical_c=low_critical, source='smartctl')
               for label, value in values if value is not None]
    measured = [sensor['value_c'] for sensor in sensors if sensor['value_c'] is not None]
    if not measured:
        status = 'probe_failed' if sensors else 'unavailable'
        detail = 'Malformed SMART temperature data' if sensors else 'This device does not report SMART temperature'
        result = _empty(status, detail)
    else:
        complete = len(measured) == len(sensors)
        result = dict(value_c=max(measured), complete=complete, sensor_readings=sensors, source='smartctl',
                      status='available' if complete else 'probe_failed',
                      detail='' if complete else 'Some reported SMART temperature channels were unreadable')
    # Bits 3–7 are device-health or history flags, not query validity. Report
    # them without applying firmware thresholds to LVS's configured policy.
    return dict(result, warning_c=warning, critical_c=critical, low_critical_c=low_critical,
                smartctl_exit_status=returncode)


class ThermalTemperatureReader:
    """Prefer native sensors. Pace SMART and keep runtime refresh off the guard loop."""

    maximum_sample_age = _MAX_AGE

    def __init__(self, native_temperature, *, clock=time.monotonic, run=subprocess.run,
                 find_tool=smartctl_path, endpoint=_endpoint, enabled=None, retry_transient_timeouts=False):
        self.native_temperature = native_temperature
        self.clock, self.run, self.find_tool, self.endpoint = clock, run, find_tool, endpoint
        self.enabled = os.geteuid() == 0 if enabled is None else enabled
        self.retry_transient_timeouts = retry_transient_timeouts
        self.cache = {}
        self.pending = {}
        self.executor = None

    def _sample(self, identity, transport):
        protocol = _PROTOCOLS.get(transport)
        path = self.find_tool()
        if not protocol or not path:
            detail = ('Install smartmontools for SMART temperature fallback' if protocol
                      else 'SMART fallback is unsupported for the selected transport')
            return _empty('unavailable', detail, 'unavailable')
        args = [path, '--json', '--info', '--attributes']
        if transport == 'nvme':
            args.append('--capabilities')  # Identify Controller warning and critical temperatures
        args.extend(['--device', protocol[0], identity['path']])
        try:
            before = self.endpoint(identity)
        except (OSError, ValueError, KeyError) as exc:
            return _empty('identity_mismatch', str(exc))
        try:
            result = self.run(args, check=False, timeout=_TIMEOUT, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, env={'PATH': '/usr/sbin:/usr/bin', 'LC_ALL': 'C'})
        except subprocess.TimeoutExpired:
            return dict(_empty('probe_failed', 'SMART temperature query timed out'), failure_reason='timeout')
        except OSError as exc:
            return _empty('probe_failed', f'SMART temperature query failed: {exc}')
        try:
            if self.endpoint(identity) != before:
                raise ValueError('SMART target changed during the temperature query')
        except (OSError, ValueError, KeyError) as exc:
            return _empty('identity_mismatch', str(exc))
        try:
            payload = json.loads(result.stdout)
        except (ValueError, TypeError):
            return _empty('probe_failed', 'smartctl did not return valid JSON')
        return parse_smart_temperature(_mapping(payload), result.returncode, identity, protocol[1])

    def _timed_sample(self, identity, transport, allow_early_retry=False):
        started_at = self.clock()
        result = self._sample(identity, transport)
        if allow_early_retry and result.get('failure_reason') == 'timeout':
            result['retry_after_monotonic'] = self.clock() + 1
        return dict(result, sampled_at_monotonic=started_at)

    def _smart(self, row, *, background, fresh):
        identity, transport = row['identity'], _probe_transport(row)
        key = (transport, tuple(sorted(identity.items())))
        if fresh and key in self.pending:
            value = self.pending.pop(key).result()
            self.cache[key] = value
            return value
        for pending_key, future in list(self.pending.items()):
            if future.done():
                self.cache[pending_key] = future.result()
                del self.pending[pending_key]
        value = self.cache.get(key)
        age = self.clock() - value['sampled_at_monotonic'] if value is not None else math.inf
        if not fresh and value is not None:
            retry_after = value.get('retry_after_monotonic') if background else None
            if self.clock() < (retry_after if retry_after is not None else value['sampled_at_monotonic'] + _POLL_SECONDS):
                return value
        if not background and key not in self.pending:
            value = self._timed_sample(identity, transport)
            self.cache[key] = value
            return value
        if key not in self.pending and len(self.pending) < _MAX_BACKGROUND_PROBES:
            if self.executor is None:
                self.executor = ThreadPoolExecutor(max_workers=_MAX_BACKGROUND_PROBES,
                                                   thread_name_prefix='lvs-smart')
            early_retry = self.retry_transient_timeouts and (value or {}).get('failure_reason') != 'timeout'
            self.pending[key] = self.executor.submit(self._timed_sample, identity, transport, early_retry)
        if value is not None and age <= _MAX_AGE:
            return value
        result = _empty('probe_failed', 'SMART temperature sample is stale or refresh did not complete')
        return dict(result, freshness='stale' if value is not None else 'pending',
                    sampled_at_monotonic=value.get('sampled_at_monotonic') if value is not None else None)

    def _read(self, row, *, background=False, fresh=False):
        native = self.native_temperature(row)
        if native.get('complete'):
            return dict(native, source='hwmon', status='available', detail='', sampled_at_monotonic=self.clock())
        if self.enabled:
            fallback = self._smart(row, background=background, fresh=fresh)
        else:
            fallback = _empty('unavailable', 'SMART fallback is deferred to the trusted Thermal Assist helper',
                              'unavailable')
        if native.get('sensor_readings'):
            # Missing native channels may include the hottest physical sensor.
            # Preserve every known temperature without implying full coverage.
            measured = [v for v in (native.get('value_c'), fallback.get('value_c')) if v is not None]
            observed = [*native['sensor_readings'], *fallback['sensor_readings']]
            source = 'hwmon+smartctl' if fallback['sensor_readings'] else 'hwmon'
            status = 'identity_mismatch' if fallback['status'] == 'identity_mismatch' else 'probe_failed'
            return dict(fallback, value_c=max(measured, default=None), complete=False,
                        source=source, status=status, detail='Native temperature channels are incomplete',
                        sensor_readings=observed)
        return fallback

    def __call__(self, row):
        return self._read(row)

    def poll(self, row):
        return self._read(row, background=True)

    def fresh(self, row):
        return self._read(row, fresh=True)

    def close(self):
        if self.executor is not None:
            self.executor.shutdown(wait=True, cancel_futures=True)
            self.executor = None
        self.pending.clear()
        self.cache.clear()

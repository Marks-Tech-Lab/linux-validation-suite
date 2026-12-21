"""Ordinary drive telemetry, independent of workload eligibility."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import time

from .lvs_storage_thermal import (
    NVME_STOP_C, NVME_WARNING_C, SHARED_DATA_TEMPERATURE_DEFAULTS, valid_configured_temperature,
)
from .lvs_storage_thermal_smart import ThermalTemperatureReader
from .lvs_storage_activity import PhysicalDriveActivity, activity_catalog
from .lvs_telemetry_storage_sources import discover_storage_temp_sources, storage_block_devices, valid_storage_firmware_limit

STATUS_CODES = {
    'unavailable': 0, 'available': 1, 'cached': 2, 'stale': 3,
    'probe_failed': 4, 'identity_mismatch': 5, 'pending': 6, 'incomplete': 7,
}
SOURCE_CODES = {'hwmon': 1, 'smartctl': 2, 'hwmon+smartctl': 3}


def drive_policy(media, overrides):
    warning, stop = (NVME_WARNING_C, NVME_STOP_C) if media == 'nvme' else (
        SHARED_DATA_TEMPERATURE_DEFAULTS.get(media, (None, None)))
    if not isinstance(overrides, dict):
        return warning, stop
    proposed_stop = overrides.get('stop_c')
    proposed_warning = overrides.get('warning_c')
    if valid_configured_temperature(proposed_stop):
        stop = proposed_stop
    if valid_configured_temperature(proposed_warning):
        warning = proposed_warning
    if warning is not None and stop is not None and warning >= stop:
        warning = None
    return warning, stop


class DriveTelemetry:
    def __init__(self, read_text, read_temperature, *, enhanced=False, overrides=None,
                 block_root=Path('/sys/block'), hwmon_root=Path('/sys/class/hwmon')):
        self.devices = storage_block_devices(block_root, read_text)
        activity_devices = self.devices.copy()
        self.block_root = block_root
        self.verify_live_identity = block_root == Path('/sys/block')
        controllers = {}
        for name, row in list(self.devices.items()):
            if row['transport'] == 'nvme':
                controller = Path(row['identity']['sysfs']).parent
                if controller in controllers:
                    del self.devices[name]
                else:
                    controllers[controller] = name
        self.sources = []
        self.read_temperature = read_temperature
        self.device_inodes = {}
        for name in activity_devices:
            try:
                self.device_inodes[name] = (block_root / name).stat().st_ino
            except OSError:
                continue
        self.overrides = overrides if isinstance(overrides, dict) else {}
        self.native = {}
        native_sources = discover_storage_temp_sources(hwmon_root, block_root, read_text, devices=self.devices)
        for sensor in native_sources:
            if sensor['block_name']:
                self.native.setdefault(sensor['block_name'], []).append(sensor)
        self.secondary = {}
        self.primary = {}
        for index, (name, row) in enumerate(self.devices.items()):
            identity = row['identity']
            warning, stop = drive_policy(row['drive_class'], self.overrides.get(identity['device_id']))
            self.primary[name] = {
                'key': f'storage_drive_{index}_temp_c', 'kind': 'storage_temp', 'drive_index': index,
                'block_name': name, 'device_name': row['model'], 'label': f'{row["model"]} ({name}) hottest sensor',
                'physical_drive_id': identity['device_id'], 'serial': identity['serial'],
                'attachment': row['attachment'], 'drive_class': row['drive_class'], 'pcie_link': row['pcie_link'],
                'path': next((sensor['path'] for sensor in self.native.get(name, ())), ''),
                'warn_c': warning, 'fail_c': stop, 'provider': 'drive_telemetry',
            }
            self.sources.append(self.primary[name])
        self.activity = PhysicalDriveActivity(activity_devices, self.primary, read_text, self._same_endpoint)
        self.last_observation = {}
        self.next_drive = 0
        self.auxiliary_drives = set()
        self.auxiliary_readings = {}
        self.enhanced = enhanced
        self.reader = ThermalTemperatureReader(
            self._native_reading, run=self._run_smart, enabled=True, retry_transient_timeouts=True)

    def _run_smart(self, args, **kwargs):
        if os.geteuid() != 0 and not os.access(args[-1], os.R_OK):
            if not self.enhanced:
                return self._permission_unavailable()
            try:
                sudo = Path('/usr/bin/sudo').resolve(strict=True)
            except OSError:
                return self._permission_unavailable()
            from .lvs_storage_thermal_system import owned_path
            try:
                owned_path(sudo)
            except (OSError, ValueError):
                return self._permission_unavailable()
            result = subprocess.run([str(sudo), '-n', '--', *args], **kwargs)
            if result.returncode == 1 and not result.stdout and result.stderr.startswith('sudo:'):
                return self._permission_unavailable()
            return result
        return subprocess.run(args, **kwargs)

    @staticmethod
    def _permission_unavailable():
        return subprocess.CompletedProcess([], 2, '{"json_format_version":[1,0],"smartctl":'
                                            '{"exit_status":2,"messages":[{"string":"Permission denied"}]}}', '')

    def _native_reading(self, row):
        sensors = []
        for source in self.native.get(row['identity']['name'], ()):
            path = Path(source['path'])
            sensors.append(dict(path=str(path), label=source['label'], source='hwmon',
                                value_c=self.read_temperature(path),
                                warning_c=valid_storage_firmware_limit(self.read_temperature(path.with_name(path.name.replace('_input', '_max')))),
                                critical_c=valid_storage_firmware_limit(self.read_temperature(path.with_name(path.name.replace('_input', '_crit')))),
                                sampled_at_monotonic=time.monotonic()))
        values = [s['value_c'] for s in sensors if s['value_c'] is not None]
        return dict(value_c=max(values, default=None), complete=bool(sensors) and len(values)==len(sensors),
                    sensor_readings=sensors,
                    warning_c=min((s['warning_c'] for s in sensors if s['warning_c'] is not None), default=None),
                    critical_c=min((s['critical_c'] for s in sensors if s['critical_c'] is not None), default=None))

    def use_auxiliary(self, device_ids, snapshot=None):
        self.auxiliary_drives = set(device_ids)
        self.auxiliary_readings = {
            device['device_id']: device['observation']['temperature']
            for device in (snapshot or {}).get('devices', ())
            if isinstance(device.get('observation'), dict)
            and isinstance(device['observation'].get('temperature'), dict)
            and device.get('state') == 'running'
        }

    def _same_endpoint(self, name, identity):
        if not self.verify_live_identity:
            return True
        endpoint = self.block_root / name
        try:
            return (endpoint.stat().st_ino == self.device_inodes.get(name)
                    and str(endpoint.resolve()) == identity['sysfs'])
        except OSError:
            return False

    def sample(self, sample_time):
        values = self.activity.sample(sample_time)
        drives = list(self.devices.items())
        if drives:
            offset = self.next_drive
            self.next_drive = (offset + 1) % len(drives)
            drives = drives[offset:] + drives[:offset]
        for name, row in drives:
            primary = self.primary[name]
            key = primary['key']
            stem = key.removesuffix('_temp_c')
            identity = row['identity']['device_id']
            if not self._same_endpoint(name, row['identity']):
                reading = dict(status='identity_mismatch')
            elif identity in self.auxiliary_drives:
                reading = self._native_reading(row)
                if reading['complete']:
                    reading.update(source='hwmon', status='available', sampled_at_monotonic=time.monotonic())
                else:
                    shared = self.auxiliary_readings.get(identity, {})
                    stamp = shared.get('sampled_at_monotonic')
                    if isinstance(stamp, (int, float)) and 0 <= sample_time - stamp <= self.reader.maximum_sample_age:
                        reading = shared
                    elif reading['value_c'] is not None:
                        reading.update(source='hwmon', status='probe_failed', sampled_at_monotonic=time.monotonic())
                    else:
                        reading.update(status='stale' if shared else 'pending')
            else:
                reading = self.reader.poll(row)
            timestamp = reading.get('sampled_at_monotonic')
            status = reading.get('freshness') or reading.get('status', 'unavailable')
            if status == 'probe_failed' and reading.get('source') == 'hwmon+smartctl':
                status = 'incomplete'
            if status == 'available' and timestamp is not None:
                if self.last_observation.get(name) == timestamp:
                    status = 'cached'
                self.last_observation[name] = timestamp
            if reading.get('value_c') is not None:
                primary['measurement_status'] = 'measured'
            else:
                primary.setdefault('measurement_status', 'unavailable')
            values[stem + '_temperature_status'] = STATUS_CODES.get(status, STATUS_CODES['probe_failed'])
            values[stem + '_temperature_query_timeout'] = int(reading.get('failure_reason') == 'timeout')
            values[stem + '_temperature_source'] = SOURCE_CODES.get(reading.get('source'))
            values[stem + '_temperature_sample_monotonic'] = timestamp
            values[stem + '_temperature_firmware_warning_c'] = reading.get('warning_c')
            values[stem + '_temperature_firmware_critical_c'] = reading.get('critical_c')
            values[key] = reading.get('value_c')
            for channel in reading.get('sensor_readings', ()):
                signature = (name, channel.get('source') or reading.get('source'), channel.get('path'), channel.get('label'))
                source = self.secondary.get(signature)
                if source is None:
                    index = 1 + sum(existing[0] == name for existing in self.secondary)
                    source = dict(primary, kind='storage_temp_secondary', sensor_index=index, primary_key=key,
                                  key=f'{stem}_sensor_{index}_temp_c', label=channel.get('label') or f'Sensor {index}',
                                  path=channel.get('path') or '')
                    self.secondary[signature] = source
                    self.sources.append(source)
                values[source['key']] = channel.get('value_c')
                values[source['key'].removesuffix('_temp_c') + '_temperature_sample_monotonic'] = (
                    channel.get('sampled_at_monotonic') or timestamp)
        return values

    def activity_catalog(self):
        return activity_catalog(self.activity.sources)

    def emergency_on_selected(self, samples, active_ids, stage_start):
        if not samples:
            return False
        sample = samples[-1]
        for source in self.primary.values():
            threshold = source['fail_c']
            if source['physical_drive_id'] not in active_ids or threshold is None:
                continue
            key = source['key']
            value = sample.values.get(key)
            stamp = sample.values.get(key.removesuffix('_temp_c') + '_temperature_sample_monotonic')
            if value is not None and stamp is not None and stamp >= stage_start and value >= threshold:
                return True
        return False

    def close(self):
        self.reader.close()

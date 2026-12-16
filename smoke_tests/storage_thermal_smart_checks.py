"""Synthetic SMART fallback checks. No host device is opened."""

import json
from pathlib import Path
import subprocess
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from Modules.lvs_storage_thermal_smart import (
    ThermalTemperatureReader,
    parse_smart_temperature,
    smartctl_dependency,
)


def smart_payload(protocol='SCSI', status=0, **kwargs):
    return dict(json_format_version=[1, 0], smartctl={'exit_status': status}, device={'protocol': protocol}, **kwargs)


def run_thermal_smart_checks():
    sas = {'serial': 'TOSHIBA SAS 123', 'wwn': 'naa.5000039ef80a7659', 'path': '/dev/sdh'}
    sas_payload = smart_payload(serial_number='TOSHIBA SAS 123', logical_unit_id='0x5000039ef80a7659',
                                temperature={'current': 30, 'drive_trip': 65})
    reading = parse_smart_temperature(sas_payload, 0, sas, 'SCSI')
    assert reading['complete'] and reading['value_c'] == 30 and reading['critical_c'] == 65
    assert parse_smart_temperature(sas_payload, 0, dict(sas, wwn='naa.5000039ef80a7658'),
                                   'SCSI')['status'] == 'identity_mismatch'
    assert parse_smart_temperature(sas_payload, 0, sas, 'ATA')['status'] == 'identity_mismatch'
    assert parse_smart_temperature(sas_payload, 0, dict(sas, serial=''), 'SCSI')['complete']
    assert parse_smart_temperature(sas_payload, 2, sas, 'SCSI')['status'] == 'probe_failed'
    assert parse_smart_temperature(dict(sas_payload, smartctl={'exit_status': 4}), 4, sas,
                                   'SCSI')['status'] == 'probe_failed'
    assert parse_smart_temperature(dict(sas_payload, smartctl={'exit_status': 64}), 64, sas,
                                   'SCSI')['smartctl_exit_status'] == 64
    absent = dict(sas_payload, smartctl={'exit_status': 2, 'messages': [{'string': 'Permission denied'}]})
    assert parse_smart_temperature(absent, 2, sas, 'SCSI')['status'] == 'unavailable'
    assert parse_smart_temperature(dict(sas_payload, temperature={}), 0, sas, 'SCSI')['status'] == 'unavailable'
    assert parse_smart_temperature(dict(sas_payload, temperature={'current': True}), 0, sas,
                                   'SCSI')['status'] == 'probe_failed'

    ata = smart_payload('ATA', serial_number='ATA0123', wwn={'naa': 5, 'oui': 0x111111, 'id': 0x222222222},
                        temperature={'current': 32, 'op_limit_max': 55})
    reading = parse_smart_temperature(ata, 0, {'wwn': '0x5111111222222222'}, 'ATA')
    assert reading['source'] == 'smartctl' and reading['warning_c'] == 55 and reading['value_c'] == 32
    nvme_identity = {'serial': 'NVME0123', 'wwn': 'eui.0025384641b961e9'}
    nvme = smart_payload('NVMe', serial_number='NVME0123',
                         nvme_namespaces=[{'id': 1, 'eui64': {'oui': 0x002538, 'ext_id': 0x4641b961e9}}],
                         nvme_composite_temperature_threshold={'warning': 72, 'critical': 82},
                         nvme_smart_health_information_log={'temperature': 60, 'temperature_sensors': [58, None, 68]})
    reading = parse_smart_temperature(nvme, 0, nvme_identity, 'NVMe')
    assert reading['value_c'] == 68 and reading['complete'] and reading['warning_c'] == 72
    assert reading['critical_c'] == 82 and [s['label'] for s in reading['sensor_readings']] == [
        'Composite', 'Sensor 1', 'Sensor 3']
    assert parse_smart_temperature(nvme, 0, dict(nvme_identity, wwn='eui.0025384641b961e8'),
                                   'NVMe')['status'] == 'identity_mismatch'

    row = {'identity': sas, 'transport': 'sas'}
    now = [0]
    probe_started, allow_result = Event(), Event()
    native = Mock(return_value={'complete': True, 'value_c': 33})

    def run(*args, **kwargs):
        assert args[0] == ['/usr/sbin/smartctl', '--json', '--info', '--attributes', '--device', 'scsi', '/dev/sdh']
        assert kwargs['timeout'] == 2 and kwargs['stdin'] == subprocess.DEVNULL
        if now[0] >= 5:
            probe_started.set()
            assert allow_result.wait(2)
        return SimpleNamespace(returncode=0, stdout=json.dumps(sas_payload))

    query = Mock(side_effect=run)
    reader = ThermalTemperatureReader(native, clock=lambda: now[0], find_tool=lambda: '/usr/sbin/smartctl',
                                      endpoint=lambda _: (1, 2, Path('/sys/example')), run=query, enabled=True)
    try:
        assert reader(row)['source'] == 'hwmon' and query.call_count == 0
        native.return_value = {'complete': False, 'sensor_readings': []}
        assert reader(row)['sampled_at_monotonic'] == 0
        now[0] = 4
        assert reader.poll(row)['value_c'] == 30 and query.call_count == 1
        now[0] = 5
        assert reader.poll(row)['value_c'] == 30
        assert probe_started.wait(2)
        now[0] = 9
        assert reader.poll(row)['status'] == 'probe_failed'
        allow_result.set()
        assert reader.fresh(row)['sampled_at_monotonic'] == 5
        assert query.call_count == 2
        native.return_value = {'complete': False, 'value_c': 77, 'sensor_readings': [{'value_c': 77}, {'value_c': None}]}
        partial = reader.poll(row)
        assert partial['value_c'] == 77 and not partial['complete'] and partial['status'] == 'probe_failed'
    finally:
        allow_result.set()
        reader.close()

    native.return_value = {'complete': False, 'sensor_readings': []}
    reader = ThermalTemperatureReader(native, find_tool=lambda: '/usr/sbin/smartctl', enabled=False, run=query)
    assert reader(row)['status'] == 'unavailable' and query.call_count == 2
    reader = ThermalTemperatureReader(native, find_tool=lambda: None, enabled=True)
    assert reader(row)['status'] == 'unavailable'
    timeout = Mock(side_effect=subprocess.TimeoutExpired('smartctl', 2))
    reader = ThermalTemperatureReader(native, find_tool=lambda: '/usr/sbin/smartctl',
                                      endpoint=lambda _: 'endpoint', run=timeout, enabled=True)
    assert 'timed out' in reader(row)['detail']
    clock = [10.]
    timeout_then_success = Mock(side_effect=[
        subprocess.TimeoutExpired('smartctl', 2),
        SimpleNamespace(returncode=0, stdout=json.dumps(sas_payload)),
    ])
    reader = ThermalTemperatureReader(native, clock=lambda: clock[0],
                                      find_tool=lambda: '/usr/sbin/smartctl', endpoint=lambda _: 'endpoint',
                                      run=timeout_then_success, enabled=True, retry_transient_timeouts=True)
    try:
        reader.poll(row)
        for future in list(reader.pending.values()):
            assert future.result(timeout=2)['failure_reason'] == 'timeout'
        clock[0] = 10.99
        assert reader.poll(row)['failure_reason'] == 'timeout'
        assert timeout_then_success.call_count == 1
        clock[0] = 11.
        reader.poll(row)
        for future in list(reader.pending.values()):
            future.result(timeout=2)
        observed = reader.poll(row)
        assert observed['value_c'] == 30 and observed['sampled_at_monotonic'] == 11.
        clock[0] = 14.99
        assert reader.poll(row) == observed and timeout_then_success.call_count == 2
    finally:
        reader.close()

    endpoint = Mock(side_effect=['original endpoint', 'replacement endpoint'])
    reader = ThermalTemperatureReader(native, find_tool=lambda: '/usr/sbin/smartctl',
                                      endpoint=endpoint, run=query, enabled=True)
    assert reader(row)['status'] == 'identity_mismatch'

    with patch('Modules.lvs_storage_thermal_smart.smartctl_path', return_value='/usr/sbin/smartctl'):
        dependency = smartctl_dependency()
        assert dependency['available'] and not dependency['required'] and dependency['package'] == 'smartmontools'
    with patch('Modules.lvs_storage_thermal_smart.smartctl_path', return_value=None):
        assert not smartctl_dependency()['available']

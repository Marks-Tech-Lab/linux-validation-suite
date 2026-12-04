"""Generic emergency policy checks using controlled synthetic storage only."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

from Modules.lvs_storage_thermal import ThermalConfig
from Modules.lvs_storage_thermal_targets import temperature
from Modules.lvs_telemetry_collector import TelemetryCollector
from smoke_tests.storage_thermal_foundation_checks import rejects
from smoke_tests.storage_thermal_runner_checks import RunnerFixture


def run_generic_emergency_policy_checks():
    rejects(lambda: ThermalConfig(temperature_limit_c=float('inf')))
    rejects(lambda: ThermalConfig(temperature_limit_c=115, temperature_warning_c=115))
    rejects(lambda: ThermalConfig(temperature_limit_c=10**400))
    assert ThermalConfig(temperature_limit_c=250).temperature_limit_c == 250

    from Modules.lvs_storage_thermal_execution import prepare
    from Modules.lvs_storage_thermal_stage import apply_profile_decisions
    from smoke_tests.storage_thermal_execution_checks import fixture as mixed_profile
    profile, stage = mixed_profile()
    stage.modules.storage_thermal.temperature_limit_c = None
    with patch('Modules.lvs_storage_thermal_runtime.inspect', side_effect=AssertionError('runtime inspected without a stop')):
        plan, = prepare(profile, None, None, session_only=True).values()
    assert plan['status'] == 'BLOCKED' and 'Set an emergency stop' in plan['operator_reason']
    stage_report = dict(issues=[], warnings=[], runnable=True, workloads=['cpu', 'storage_thermal'],
                        storage_thermal=plan)
    apply_profile_decisions(profile, [stage_report])
    assert stage_report['runnable'] and 'cpu' in stage_report['workloads']

    with tempfile.TemporaryDirectory() as root:
        fixture = RunnerFixture(root)
        first, second, threshold = (Path(root) / name for name in ('sensor-a', 'sensor-b', 'crit-b'))
        first.write_text('101000\n')
        second.write_text('41000\n')
        threshold.write_text('42000\n')
        sources = [dict(path=str(first)), dict(path=str(second), critical_path=str(threshold))]
        fixture.runner.temperature = lambda row: temperature(dict(sensors=sources))
        reading = fixture.runner.temperature({})
        assert reading['value_c'] == 101 and reading['critical_c'] == 42 and reading['complete']
        assert reading['sensor_readings'][0]['critical_c'] is None
        assert reading['sensor_readings'][1]['critical_c'] == 42

        unconfigured = fixture.plan(ThermalConfig())
        assert unconfigured['status'] == 'BLOCKED'
        assert 'set an emergency stop' in ' '.join(unconfigured['devices'][0]['reasons'])
        assert not fixture.children
        configured = ThermalConfig(temperature_limit_c=110)
        assert fixture.plan(configured)['status'] == 'READY'
        threshold.write_text('garbled')
        assert fixture.plan(configured)['status'] == 'READY'
        assert fixture.plan(ThermalConfig(temperature_limit_c=50, temperature_warning_c=45))['status'] == 'BLOCKED'
        first.write_text('110000\n')
        assert fixture.plan(configured)['status'] == 'BLOCKED'
        first.write_text('151000\n')
        assert fixture.runner.temperature({})['value_c'] == 151
        collector = SimpleNamespace(
            _storage_temp_sources=[dict(path=str(first), key='storage_drive_0_temp_c')],
            _safe_read_text=lambda path: path.read_text(),
        )
        assert TelemetryCollector._read_storage_temps(collector) == {'storage_drive_0_temp_c': 151}
        assert fixture.plan(ThermalConfig(temperature_limit_c=200))['status'] == 'READY'
        second.unlink()
        assert fixture.plan(ThermalConfig(temperature_limit_c=200))['status'] == 'BLOCKED'

    for value in (110, None):
        with tempfile.TemporaryDirectory() as root:
            fixture = RunnerFixture(root, 2)
            failed = fixture.rows[0]['device_id']

            def read(row):
                hot = row['device_id'] == failed and len(fixture.children) == 2
                measured = value if hot else 101
                return dict(value_c=measured, complete=measured is not None, critical_c=42)

            fixture.runner.temperature = read
            _, evidence = fixture.run(ThermalConfig(duration_seconds=3, temperature_limit_c=110))
            affected, healthy = evidence['devices']
            assert affected['state'] == 'failed' and affected['safety_stop']
            assert healthy['state'] == 'completed' and not healthy['safety_stop']
            assert affected['cleanup_confirmed'] and healthy['cleanup_confirmed']
            assert affected['temperature_status'] == ('unavailable' if value is None else 'monitored')
            assert affected['last_observation']['temperature']['critical_c'] == 42
            assert evidence['verdict'] == 'FAIL'

    with tempfile.TemporaryDirectory() as root:
        fixture = RunnerFixture(root)
        fixture.runner.final_temperature = lambda row: dict(value_c=50, complete=True, critical_c=80)
        _, evidence = fixture.run(ThermalConfig(duration_seconds=1, temperature_limit_c=50, temperature_warning_c=45))
        final, = evidence['devices']
        assert final['safety_stop'] and final['cleanup_confirmed']
        assert final['stop_reason'] == 'final temperature stop limit reached'

    for warning in (None, 100):
        with tempfile.TemporaryDirectory() as root:
            fixture = RunnerFixture(root)
            fixture.temp = 101
            _, evidence = fixture.run(ThermalConfig(duration_seconds=1, temperature_limit_c=110,
                                                   temperature_warning_c=warning))
            final, = evidence['devices']
            assert final['state'] == 'completed' and not final['safety_stop']
            assert final['temperature_warning'] == (warning is not None)

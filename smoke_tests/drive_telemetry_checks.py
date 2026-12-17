"""Drive samples through stage evaluation, parsed data, and generated reports."""
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from Modules.lvs_drive_telemetry import DriveTelemetry, drive_policy
from Modules.lvs_gpu_progress import live_system_progress_parts
from Modules.lvs_live_telemetry import build_live_telemetry_snapshot
from Modules.lvs_compat_export_helpers import build_storage_temperature_tests
from Modules.lvs_report import generate_report
from Modules.lvs_sensor_events import stage_sensor_events
from Modules.lvs_summary_text import SummaryTextBuilder
from Modules.lvs_run_finalization import finalize_run_stage_windows
from Modules.lvs_telemetry_samples import Sample, write_telemetry_csv
from Modules.lvs_telemetry_sources import telemetry_source_record
from smoke_tests.new_telemetry_report_integration_checks import _fixture, _write_json
from Modules.lvs_segment_parser_services import build_segment_parser_services


def run_drive_telemetry_checks():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        _fixture(root)
        block = root/'sys/block'
        hwmon = root/'sys/hwmon'
        block.mkdir(parents=True)
        hwmon.mkdir()
        for index, name in enumerate(('sda', 'sdb', 'sdc')):
            device = root/f'sys/pci/ata{index}/target'
            disk = device/'block'/name
            for group in (disk/'queue', disk/'holders', device/'hwmon'):
                group.mkdir(parents=True, exist_ok=True)
            (block/name).symlink_to(disk)
            (disk/'device').symlink_to(device)
            (disk/'size').write_text('2048')
            (disk/'dev').write_text(f'8:{16*index}')
            (disk/'queue/rotational').write_text('1')
            (disk/'wwid').write_text(f'naa.500000000000000{index}')
            (device/'model').write_text('Same model')
            (device/'serial').write_text(f'SERIAL{index}')
            if index:
                (disk/'holders'/('md127' if index == 1 else 'dm-0')).mkdir()
            if index == 0:
                sensor = device/'hwmon/hwmon0'
                sensor.mkdir()
                (hwmon/'hwmon0').symlink_to(sensor)
                (sensor/'name').write_text('drivetemp')
                (sensor/'temp1_input').write_text('41000')

        def read(path):
            try:
                return path.read_text().strip()
            except OSError:
                return None

        monitor = DriveTelemetry(read, lambda path: int(read(path))/1000 if read(path) else None,
                                 block_root=block, hwmon_root=hwmon,
                                 overrides={'wwn:naa.5000000000000000': {'warning_c': 35, 'stop_c': 40}})
        with patch("Modules.lvs_drive_telemetry.os.geteuid", return_value=1000), \
             patch("Modules.lvs_drive_telemetry.os.access", return_value=False), \
             patch("Modules.lvs_drive_telemetry.Path.resolve", return_value=Path("/usr/bin/sudo")), \
             patch("Modules.lvs_storage_thermal_system.owned_path"), \
             patch("Modules.lvs_drive_telemetry.subprocess.run") as run:
            args = ["/usr/bin/smartctl", "--json", "--device", "scsi", "/dev/sdh"]
            assert monitor._run_smart(args, timeout=2).returncode == 2
            run.assert_not_called()
            monitor.enhanced = True
            monitor._run_smart(args, timeout=2)
            run.assert_called_once_with(["/usr/bin/sudo", "-n", "--", *args], timeout=2)
            monitor.enhanced = False
        stamp = [1.0]

        def read_temperature(row):
            name = row['identity']['name']
            if name == 'sda':
                return dict(monitor._native_reading(row), sampled_at_monotonic=stamp[0], source='hwmon', status='available')
            if name == 'sdb':
                return dict(value_c=31, sampled_at_monotonic=1.0, source='smartctl', status='available',
                            sensor_readings=[dict(label='Drive', source='smartctl', value_c=31)], critical_c=65)
            return dict(value_c=None, status='probe_failed', freshness='stale', sampled_at_monotonic=-10)

        with patch.object(monitor.reader, 'poll', side_effect=read_temperature):
            samples = [Sample(1, monitor.sample(1))]
            stamp[0] = 2.0
            samples.append(Sample(2, monitor.sample(2)))
        assert samples[1].values['storage_drive_1_temperature_status'] == 2
        assert samples[1].values['storage_drive_2_temperature_status'] == 3
        assert drive_policy('hdd', {'stop_c': 45}) == (None, 45)
        thermal_id = 'wwn:naa.5000000000000001'
        monitor.use_auxiliary([thermal_id], {'devices': [
            {'device_id': thermal_id, 'state': 'running', 'observation': {'temperature': {
                'value_c': 31, 'sampled_at_monotonic': 1., 'source': 'smartctl', 'status': 'available'}}}]})
        with patch.object(monitor.reader, 'poll', side_effect=read_temperature) as reader:
            merged = monitor.sample(2)
            assert merged['storage_drive_1_temp_c'] == 31
            assert all(call.args[0]['identity']['name'] != 'sdb' for call in reader.call_args_list)
        monitor.use_auxiliary(())
        assert monitor.emergency_on_selected(samples, {'wwn:naa.5000000000000000'}, 1)
        assert not monitor.emergency_on_selected(samples, {thermal_id}, 1)
        live = SimpleNamespace(samples=samples, _storage_temp_sources=monitor.sources)
        snapshot = build_live_telemetry_snapshot(live, samples[-1])
        assert any('cached (smartctl)' in status for status in snapshot.storage_temperature_status)
        assert 'storage_drive_2_temperature_status=stale' in live_system_progress_parts(live)
        window = SimpleNamespace(analysis_start=1, analysis_end=2,
                                 storage_thermal_summary={'executed_devices': ['wwn:naa.5000000000000001']})
        telemetry = SimpleNamespace(_storage_temp_sources=monitor.sources)
        metrics = build_segment_parser_services(lambda _: False).temperature_metrics
        drives = metrics.storage_temp_entries(samples, telemetry, window)
        assert [d['ThermalAssessment'] for d in drives] == ['FAIL', 'PASS', 'UNASSESSED']
        assert [d['Temperatures']['SampleCount'] for d in drives] == [2, 1, 0]
        assert not drives[0]['ThermalAssistExercised'] and drives[1]['ThermalAssistExercised']
        assert drives[0]['Attachment'] and drives[0]['Serial'] != drives[1]['Serial']
        assert drives[1]['Coverage']['Sources'] == ['smartctl']
        trimmed = metrics.storage_temp_entries(samples, telemetry, SimpleNamespace(analysis_start=1.5, analysis_end=2))
        assert trimmed[1]['ThermalAssessment'] == 'UNASSESSED'
        def thresholds(key):
            return next(({'warn_c': s['warn_c'], 'fail_c': s['fail_c']} for s in monitor.sources if s['key']==key), None)
        events = stage_sensor_events(samples=samples, stage_name='CPU stage', metric_thresholds=thresholds,
                                     abort_on_fail_threshold=False, gpu_thermal_throttle_hint_c=80,
                                     gpu_hotspot_warn_c=95, gpu_hotspot_fail_c=110,
                                     gpu_memory_temp_warn_c=96, gpu_memory_temp_fail_c=104)
        assert [(event['category'], event['severity']) for event in events] == [('storage_temperature', 'error')]
        worker = {'state': 'completed', 'exit_code': 0}
        stage_state = SimpleNamespace(verdict='pass', error_events=[], system_faults=[], failure_reasons=[],
                                      worker_results=[worker.copy()])
        outcome = finalize_run_stage_windows([stage_state], [{}], run_aborted=False,
                                             stage_sensor_events=lambda _: events, stage_faults=lambda _: [])
        assert outcome.overall_verdict == 'fail' and stage_state.worker_results == [worker]
        manifest = json.loads((root/'run_manifest.json').read_text())
        manifest['verdict'] = outcome.overall_verdict
        manifest['stage_windows'][0]['verdict'] = stage_state.verdict
        manifest['stage_windows'][0]['error_events'] = stage_state.error_events
        _write_json(root, 'run_manifest.json', manifest)
        segment = {'TestType':'CPU stage', 'Temperatures': {'Storage': {'Drives': drives}}}
        parsed = {'Result':'FAIL', 'Segments':[segment]}
        assert len(build_storage_temperature_tests([segment])) == 3
        _write_json(root, 'parsed_results_extended.json', {'compatibility_export': parsed})
        source_map = json.loads((root/'telemetry_source_map.json').read_text())
        for source in monitor.sources:
            key = source['key']
            source_map['fields'][key] = telemetry_source_record(key, source, category='storage', metric='temperature_c')
        _write_json(root, 'telemetry_source_map.json', source_map)
        write_telemetry_csv(samples, root/'raw_telemetry.csv')
        with (root/'raw_telemetry.csv').open() as stream:
            assert list(csv.DictReader(stream))[1]['storage_drive_1_temperature_sample_monotonic'] == '1.0'
        _, chart_path, html_path = generate_report(root, generated_at='2026-09-01T00:00:00Z')
        chart = json.loads(chart_path.read_text())
        series = {entry['field']: entry for entry in chart['stages'][0]['series']}
        assert {'storage_drive_0_temp_c', 'storage_drive_1_temp_c', 'storage_drive_1_sensor_1_temp_c'} <= series.keys()
        assert 'storage_drive_2_temp_c' not in series
        html = html_path.read_text()
        assert 'Physical drive temperatures' in html and 'SERIAL1' in html and 'UNASSESSED' in html
        text = SummaryTextBuilder().build(parsed)
        assert 'CPU stage FAIL' in text and 'CPU stage UNASSESSED' in text
        monitor.close()


def run_drive_activity_checks():
    from Modules.lvs_storage_activity import (
        PhysicalDriveActivity, STATUS, activity_catalog, storage_activity_fields, summarize_activity,
    )

    def device(name, minor, *, transport='sata', stable=None):
        controller = 'nvme/nvme0' if transport == 'nvme' else f'pci/ata{minor}'
        return dict(transport=transport, identity=dict(
            name=name, device_id=stable or f'wwn:{name}', path=f'/dev/{name}',
            serial=name, sysfs=f'/sys/devices/{controller}/{name}', major=8, minor=minor))

    def source(index, name):
        return dict(drive_index=index, physical_drive_id=devices[name]['identity']['device_id'],
                    device_name=name, attachment=f'port-{index}')

    devices = {f'sd{chr(97 + i)}': device(f'sd{chr(97 + i)}', i) for i in range(24)}
    devices.update(
        nvme0n1=device('nvme0n1', 24, transport='nvme'),
        nvme0n2=device('nvme0n2', 25, transport='nvme'),
        sdy=device('sdy', 26, stable='wwn:duplicate'), sdz=device('sdz', 27, stable='wwn:duplicate'),
    )
    primary = {name: source(index, name) for index, name in enumerate(
        name for name in devices if name != 'nvme0n2')}
    snapshots = {}
    endpoint_changes = set()
    read_count = 0

    def read(path):
        nonlocal read_count
        assert path == Path('/proc/diskstats')
        read_count += 1
        return '\n'.join(f'8 {devices[name]["identity"]["minor"]} {name} {reads} 0 {read_sectors} 0 '
                         f'{writes} 0 {write_sectors} 0 0 {ticks} 0'
                         for name, (reads, read_sectors, writes, write_sectors, ticks) in snapshots.items())

    sampler = PhysicalDriveActivity(devices, primary, read, lambda name, _: name not in endpoint_changes)
    catalog = activity_catalog(sampler.sources)
    assert len(catalog['drives']) == 27
    assert catalog['drives'][24]['block_devices'] == ['nvme0n1', 'nvme0n2']
    timeline = []
    snapshots.update({name: (400, 1024, 80, 640, 500) for name in devices})
    timeline.append(Sample(0, sampler.sample(0)))
    assert timeline[-1].values['storage_drive_0_activity_read_iops'] is None
    snapshots.update({name: (420, 1064, 90, 660, 900) for name in devices})
    timeline.append(Sample(2, sampler.sample(2)))
    measured = timeline[-1].values
    assert measured['storage_drive_0_activity_read_iops'] == 10
    assert measured['storage_drive_0_activity_write_iops'] == 5
    assert measured['storage_drive_0_activity_read_bps'] == 10_240
    assert measured['storage_drive_0_activity_write_bps'] == 5_120
    assert measured['storage_drive_0_activity_busy_percent'] == 20
    assert measured['storage_drive_24_activity_read_iops'] == 20
    assert measured['storage_drive_24_activity_busy_percent'] is None
    assert measured['storage_drive_25_activity_status'] == STATUS.index('ambiguous')
    assert measured['storage_drive_26_activity_read_iops'] is None
    snapshots['sda'] = (0, 0, 0, 0, 0)
    timeline.append(Sample(3, sampler.sample(3)))
    assert timeline[-1].values['storage_drive_0_activity_status'] == STATUS.index('counter_reset')
    endpoint_changes.add('sda')
    timeline.append(Sample(4, sampler.sample(4)))
    assert timeline[-1].values['storage_drive_0_activity_status'] == STATUS.index('identity_changed')
    endpoint_changes.clear()
    snapshots.pop('sda')
    timeline.append(Sample(5, sampler.sample(5)))
    assert timeline[-1].values['storage_drive_0_activity_status'] == STATUS.index('unavailable')
    snapshots['sda'] = (3, 6, 1, 2, 200)
    timeline.append(Sample(6, sampler.sample(6)))
    assert timeline[-1].values['storage_drive_0_activity_read_iops'] is None
    snapshots['sda'] = (123, 246, 1, 2, 1000)
    timeline.append(Sample(10, sampler.sample(10)))
    assert timeline[-1].values['storage_drive_0_activity_write_iops'] == 0
    assert read_count == len(timeline)
    devices['nvme0n3'] = device('nvme0n3', 28, transport='nvme')
    snapshots['nvme0n3'] = (10, 20, 0, 0, 5)
    changed = sampler.sample(11)
    assert changed['storage_drive_24_activity_status'] == STATUS.index('identity_changed')
    assert changed['storage_drive_24_activity_read_iops'] is None
    assert changed['storage_drive_0_activity_read_iops'] == 0
    rows = [(sample.timestamp, sample.values) for sample in timeline]
    activity = summarize_activity(catalog, rows, 0, 10)
    reads = activity['drives'][0]['metrics']['read_iops']
    assert (reads['min'], reads['avg'], reads['max']) == (10, 140/6, 30)
    assert reads['coverage_fraction'] == 0.6 and reads['sample_count'] == 2
    trimmed = summarize_activity(catalog, rows, 1, 10)['drives'][0]['metrics']['read_iops']
    assert trimmed['min'] == 30 and trimmed['observed_seconds'] == 4

    with TemporaryDirectory() as directory:
        root = Path(directory)
        _fixture(root)
        source_map = json.loads((root/'telemetry_source_map.json').read_text())
        source_map['storage_activity'] = catalog
        source_map['fields'].update(storage_activity_fields(catalog))
        _write_json(root, 'telemetry_source_map.json', source_map)
        write_telemetry_csv(timeline, root/'raw_telemetry.csv')
        report, chart, html = generate_report(root, generated_at='2026-09-01T00:00:00Z')
        assert json.loads(report.read_text())['stages'][0]['storage_activity'] == activity
        series = {series['field']: series for series in json.loads(chart.read_text())['stages'][0]['series']}
        assert series['storage_drive_0_activity_read_iops']['measured_ranges'] == [[0, 2], [6, 10]]
        assert series['storage_drive_0_activity_write_iops']['data']['v'] == [5, 0]
        assert series['storage_drive_0_activity_read_bps']['display_unit'] == 'MiB/s'
        assert 'storage_drive_24_activity_busy_percent' not in series
        assert 'storage_drive_25_activity_read_iops' not in series
        assert 'Physical-drive activity' in html.read_text() and 'Activity Avg' in html.read_text()

        from Modules.lvs_compat_exporter import CompatibilityExporter
        from Modules.lvs_profile_models import ValidationProfile
        from Modules.lvs_run_artifacts import write_final_run_artifacts
        from Modules.lvs_run_metadata import RunMetadata
        from Modules.lvs_run_models import StageWindow
        from Modules.lvs_segment_parser import SegmentParser

        window = StageWindow(stage_id='stage', stage_type='CPU', display_name='Drive activity fixture',
            started_iso='2026-09-01T00:00:00Z', ended_iso='2026-09-01T00:00:10Z',
            started_monotonic=0, ended_monotonic=10, duration_seconds=10, trim_start_seconds=0,
            trim_end_seconds=0, verdict='pass')
        telemetry = SimpleNamespace(samples=timeline, interval_seconds=2, _gpu_sources=[],
            storage_activity_catalog=lambda: catalog, source_map=lambda: source_map,
            write_csv=lambda path: write_telemetry_csv(timeline, path))
        write_final_run_artifacts(run_dir=root, manifest_payload={}, app_name='LVS', app_version='fixture',
            profile=ValidationProfile('Drive activity fixture'), metadata=RunMetadata(),
            started_iso=window.started_iso, ended_iso=window.ended_iso, total_elapsed=10,
            system_info={'Hardware': {'Gpu': [], 'Cpu': {'Name': 'Fixture CPU'}, 'Memory': {}}},
            telemetry=telemetry, stage_windows=[window],
            executed_plan=[], recovery_report={}, skipped_stages=[], run_aborted=False,
            keep_raw_telemetry=True, export_compatibility_json=True, export_extended_json=True,
            segment_parser=SegmentParser(), exporter=CompatibilityExporter(), summary_exporter=SummaryTextBuilder(),
            stage_sensor_events=lambda _: [], stage_faults=lambda _: [], capture_run_end=lambda **_: None)
        custom = json.loads((root/'parsed_results_custom.json').read_text())
        extended = json.loads((root/'parsed_results_extended.json').read_text())
        assert custom['Segments'][0]['StorageActivity'] == activity
        assert extended['storage_activity_by_stage'] == [dict(activity, stage_id='stage')]
        assert extended['compatibility_export']['Segments'][0]['StorageActivity'] == activity

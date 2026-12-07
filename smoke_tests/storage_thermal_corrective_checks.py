"""Thermal Assist preflight, command evidence, and startup fault regressions."""
from pathlib import Path
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock, patch

from Modules.lvs_storage_thermal_execution import blocked, key, schedule


def run_thermal_authoritative_heatsoak_checks():
    from Modules.lvs_dry_run import build_dry_run_plan
    from Modules.lvs_profile_models import ValidationProfile
    from Modules.lvs_run_executor import RunExecutor
    from Modules.lvs_run_metadata import RunMetadata
    from Modules.lvs_storage_thermal import stage_config
    from Modules.lvs_workload_runner import WorkloadRunner
    from smoke_tests.storage_thermal_only_checks import only_stage
    from smoke_tests.storage_thermal_preparation_review_checks import plan_for

    for capture in (False, True):
        for coverage, runnable in (
                ('none', False), ('stale', False), ('lost-hold', False), ('auxiliary', True),
                ('mixed', True), ('partial', True), ('primary', True)):
            stage = only_stage()
            stage.modules.cpu.enabled = coverage in ('mixed', 'primary')
            stage.modules.storage_thermal.enabled = coverage != 'primary'
            profile = ValidationProfile('fixture', stages=[stage])
            plan = plan_for(stage, excluded=('disk-b',) if coverage == 'partial' else ())
            plan['requires_consent'] = False
            if coverage in ('none', 'mixed'):
                plan = blocked(dict(configuration=stage_config(stage).to_dict()), 'no eligible disks')
            hold = Mock()
            hold.is_current.return_value = coverage != 'lost-hold'
            profile._thermal_execution_preparation = dict(
                stages=[] if coverage == 'stale' else schedule(profile), plans={key(stage): plan}, lease=hold)
            orchestrator = Mock()
            def preflight(_path, effective, labels):
                rows = build_dry_run_plan(WorkloadRunner(), effective, labels)
                return {'runnable': any(row['runnable'] for row in rows)}
            orchestrator.dry_run.side_effect = preflight
            orchestrator.run.return_value = Path('/tmp/lvs-mocked-result')
            executor = RunExecutor(settings=SimpleNamespace(), profile_loader=None, orchestrator=orchestrator,
                                   default_run_metadata=lambda _: RunMetadata(advanced_debug_logging=True),
                                   ensure_enhanced_telemetry_ready=lambda: False,
                                   run_heatsoak_if_requested=Mock(return_value=True))
            setup = SimpleNamespace(profile=profile, labels=['fixture'])
            launch = executor.run_profile_capture_output if capture else executor.run_profile_direct
            with patch('Modules.lvs_run_executor.build_heatsoak_debug') as debug:
                debug.return_value = (None, None)
                try:
                    launch(Path('fixture'), setup=setup, heatsoak_minutes=1)
                except RuntimeError as exc:
                    assert not runnable and 'No runnable validation plan' in str(exc)
                else:
                    assert runnable
                assert debug.call_count == int(runnable)
                assert executor.run_heatsoak_if_requested.call_count == int(runnable)
                assert orchestrator.run.call_count == int(runnable)
            assert hold.close.called
            assert not hasattr(profile, '_thermal_execution_preparation')


def run_thermal_command_numeric_checks():
    from Modules.lvs_storage_thermal_results import _rate_errors

    def check(numbers, *, spelling=None, sector=512, flag='--fio-fd'):
        fd, uid, gid, major, minor, size, block, rate, duration = numbers
        command = ['/guard', flag, *map(str, numbers)]
        if spelling is not None:
            index, value = spelling
            command[index + 2] = value
        resolved = dict(block_size=block, effective_iops=rate)
        plan = dict(backend={'guard': {'path': '/guard'}})
        identity = dict(major=major, minor=minor, size_bytes=size, logical_sector=sector)
        evidence = dict(uid=uid, gid=gid)
        if flag == '--confidential-fio-fd':
            plan['backend']['postexec_confidentiality'] = dict(status='verified', worker_uid=uid, worker_gid=gid)
            evidence['postexec_confidentiality'] = dict(
                contract_id='lvs.storage_thermal.postexec', version=1, pid=42, parent=41,
                uid=uid, gid=gid, dumpable=0, state_locked=True, thread_sync=True,
                target_deferred=True, major=major, minor=minor, size=size)
        return _rate_errors(
            dict(device_id='fixture', pid=42, effective_rate=resolved,
                 guard_evidence=evidence, command=command),
            dict(block_size=block, duration_seconds=duration),
            dict(rate=resolved, identity=identity), plan,
        )

    minimum = (3, 1, 1, 0, 0, 4096, 4096, 1, 1)
    maximum = (2**31 - 1, 2**32 - 2, 2**32 - 2, 2**32 - 1, 2**32 - 1,
               2**63 - 1, 1048576, 1000000, 86400)
    for flag in ('--fio-fd', '--confidential-fio-fd'):
        assert not check(minimum, flag=flag)
        assert not check(maximum, flag=flag)
        for index, value in enumerate(minimum):
            assert not check(minimum, spelling=(index, '0' * 30 + str(value)), flag=flag)
            for invalid in ('', '+1', '-0', ' 1', '1\n', '0_1', '١', '²', '1.0', '1\0',
                            1, True, str(2**64), '9' * 5000):
                assert check(minimum, spelling=(index, invalid), flag=flag), (index, invalid)
    for index, alternatives in enumerate((
            (2, 2**31), (0, 2**32 - 1), (0, 2**32 - 1), (-1, 2**32), (-1, 2**32),
            (4095, 2**63), (4095, 6144, 1048577), (0, 1000001), (0, 86401))):
        for invalid in alternatives:
            changed = list(maximum if invalid > minimum[index] else minimum)
            changed[index] = invalid
            assert check(changed), changed
    assert check(minimum, sector=3072)


def run_thermal_reservation_fault_checks():
    from Modules import lvs_storage_thermal_transient as transient
    root = Path('/fixture')

    for failure in ('reservation', 'after-reservation', 'qualification', 'rollback-uncertain',
                    'handoff-uncertain', 'success'):
        def reserve(_root, _manifest, *, reserved):
            if failure == 'reservation':
                raise OSError('unconfirmed systemd submission')
            reserved()
            if failure == 'after-reservation':
                raise ValueError('invalid qualification reply')
            return 64001, 64001
        with patch.object(transient, 'identity', side_effect=reserve), \
             patch.object(transient, '_qualify_runtime', return_value='/fixture/cleanup',
                          side_effect=OSError('qualification failed') if failure in ('qualification', 'rollback-uncertain') else None), \
             patch.object(transient, '_release_before_supervisor',
                          side_effect=ValueError('live cgroup') if failure == 'rollback-uncertain' else None) as rollback, \
             patch.object(transient, 'tool', side_effect=lambda name: '/usr/bin/' + name), \
             patch.object(transient.subprocess, 'run',
                          side_effect=subprocess.TimeoutExpired('systemd-run', 30) if failure == 'handoff-uncertain' else None) as launch:
            try:
                reply = transient._launch(root, {'uid': 1000, 'files': {}, 'source': {}})
            except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                assert failure != 'success'
                if failure == 'rollback-uncertain':
                    assert 'retained' in str(exc)
            else:
                assert failure == 'success' and reply['status'] == 'STARTED'
            assert rollback.call_count == int(failure in ('after-reservation', 'qualification', 'rollback-uncertain'))
            assert launch.call_count == int(failure in ('handoff-uncertain', 'success'))

    unit = 'lvs-ta-' + '1' * 16 + '.service'
    manifest = dict(uid=1000, unit='demand.service', identity_unit=unit, worker_uid=64001, worker_gid=64001)
    props = dict(Id=unit, Transient='yes', Type='oneshot', User=unit.removesuffix('.service'),
                 DynamicUser='yes', RemainAfterExit='yes', ActiveState='active', SubState='exited',
                 MainPID='0', ControlPID='0', ControlGroup='/system.slice/' + unit, InvocationID='1' * 32)
    for fault in ('none', 'competing', 'populated', 'foreign', 'changed'):
        replies = []
        def ctl(*args, **kwargs):
            if args[0] == 'stop':
                return ''
            if args[1] == manifest['unit']:
                return 'loaded' if fault == 'competing' else 'not-found'
            reply = dict(props)
            if fault == 'foreign' or (fault == 'changed' and replies):
                reply['InvocationID'] = 'unknown'
            replies.append(reply)
            return '\n'.join(f'{k}={v}' for k, v in reply.items())
        with patch.object(transient, 'systemctl', side_effect=ctl) as systemd, \
             patch.object(transient.pwd, 'getpwnam', return_value=SimpleNamespace(pw_uid=64001, pw_gid=64001)), \
             patch('Modules.lvs_storage_thermal_runtime.endpoint', return_value=Mock(
                 exists=Mock(return_value=False), is_symlink=Mock(return_value=False))), \
             patch.object(Path, 'iterdir', return_value=[]), \
             patch.object(Path, 'read_text', return_value='populated 1' if fault == 'populated' else 'populated 0'):
            try:
                transient._release_before_supervisor(manifest)
            except ValueError:
                assert fault != 'none'
            else:
                assert fault == 'none'
            assert any(call.args[0] == 'stop' for call in systemd.call_args_list) == (fault == 'none')

    # Reallocation to the same numerical UID and name cannot substitute for
    # the reservation invocation which the protected bootstrap qualified.
    manifest['identity_invocation'] = props['InvocationID']
    for fault in ('none', 'replacement', 'missing-invocation', 'missing-account', 'running', 'populated', 'changed'):
        supplied = dict(manifest)
        if fault == 'missing-invocation':
            supplied.pop('identity_invocation')
        observations = []

        def state(*args, **kwargs):
            observed = dict(props)
            if fault == 'replacement' or fault == 'changed' and observations:
                observed['InvocationID'] = '2' * 32
            if fault == 'running':
                observed['MainPID'] = '50'
            observations.append(observed)
            return '\n'.join(f'{key}={value}' for key, value in observed.items())

        with patch.object(transient, 'systemctl', side_effect=state), \
             patch.object(transient.pwd, 'getpwnam', return_value=SimpleNamespace(pw_uid=64001, pw_gid=64001),
                          side_effect=KeyError if fault == 'missing-account' else None), \
             patch.object(Path, 'read_text', return_value='populated 1' if fault == 'populated' else 'populated 0'):
            try:
                transient.verify_identity(supplied)
            except ValueError:
                assert fault != 'none'
            else:
                assert fault == 'none'


def run_thermal_preparation_cancellation_checks():
    import socket
    from Modules.lvs_storage_thermal_transient import Hold
    from Modules.lvs_storage_thermal_execution import PreparationCancelled, prepare
    from smoke_tests.storage_thermal_execution_checks import fixture
    from smoke_tests.storage_thermal_preparation_review_checks import plan_for

    for phase in ('before-build', 'after-build', 'after-start', 'during-readiness'):
        profile, stage = fixture()
        manager = Mock()
        manager.sudo_noninteractive_ready.return_value = True
        hold = Mock(generation='a' * 32)
        cancelled = phase == 'before-build'
        def candidate():
            nonlocal cancelled
            cancelled = phase == 'after-build'
            return dict(stager_sha256='stager', manifest_sha256='manifest')
        def start(_):
            nonlocal cancelled
            cancelled = phase == 'after-start'
            return hold
        def readiness(_):
            nonlocal cancelled
            cancelled = True
            return plan_for(stage)
        with patch('Modules.lvs_storage_thermal_runtime.inspect',
                   return_value=dict(status='DEFERRED', on_demand_startup=True)), \
             patch('Modules.lvs_storage_thermal_transient.prepare_candidate', side_effect=candidate) as build, \
             patch('Modules.lvs_storage_thermal_transient.approval_text', return_value='fixture'), \
             patch('Modules.lvs_storage_thermal_transient.start_and_hold', side_effect=start) as launch, \
             patch('Modules.lvs_storage_thermal_runtime.preview', side_effect=readiness) as preview:
            try:
                prepare(profile, manager, lambda: True, cancel_check=lambda: cancelled)
            except PreparationCancelled:
                pass
            else:
                raise AssertionError('cancelled preparation was retained')
        assert build.call_count == int(phase != 'before-build')
        assert launch.call_count == hold.close.call_count == int(phase in ('after-start', 'during-readiness'))
        assert preview.call_count == int(phase == 'during-readiness')
        assert not hasattr(profile, '_thermal_execution_preparation')

    for peer_data in (b'', b'unexpected'):
        conn, peer = socket.socketpair()
        with peer:
            hold = Hold.__new__(Hold)
            hold.connection = conn
            conn.setblocking(False)
            try:
                assert hold.is_current()
                if peer_data:
                    peer.sendall(peer_data)
                else:
                    peer.close()
                assert not hold.is_current()
            finally:
                hold.close()

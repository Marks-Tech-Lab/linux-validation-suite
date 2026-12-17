"""Foreground preparation and passive inspection; no sudo or device access."""
from contextlib import contextmanager
from copy import deepcopy
import io
import stat
import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch
from Modules.lvs_profile_models import StageConfig, StageModules, ModuleCpu, ModuleStorageThermal, ValidationProfile
from Modules.lvs_storage_thermal_execution import prepare, execution_scope, execution_plan
from Modules.lvs_storage_thermal_stage import preview
from Modules.lvs_run_launch import RunLaunchCoordinator, RunLaunchRequest


def fixture():
    stage=StageConfig('s1','CPU',60,modules=StageModules(cpu=ModuleCpu(enabled=True),storage_thermal=ModuleStorageThermal(enabled=True,temperature_limit_c=75)))
    return ValidationProfile('boundary',stages=[stage]),stage


def run_thermal_passive_inspection_checks():
    from Modules.lvs_storage_thermal_runtime import inspect
    from Modules.lvs_storage_thermal_stage import stage_config
    from Modules.lvs_run_preflight import RunPreflightManager
    profile,stage=fixture()
    with patch('Modules.lvs_storage_thermal_runtime.owned_path'),patch('pathlib.Path.lstat',return_value=SimpleNamespace(st_mode=stat.S_IFSOCK|0o660,st_uid=0)),patch('Modules.lvs_storage_thermal_runtime.rpc',side_effect=AssertionError('preview RPC')),patch('Modules.lvs_storage_thermal_launch.prepare',side_effect=AssertionError('preview load')):
        result=inspect(stage_config(stage));assert result['inspection_only'] and result['status']=='DEFERRED' and not result['execution_ready']
    manager=RunPreflightManager(profile_loader=None,orchestrator=SimpleNamespace(dry_run=lambda *a:dict(validation={},enabled_stage_count=1,runnable_stage_count=1)),profile_reports=None,ensure_ready=lambda:(_ for _ in ()).throw(AssertionError('preflight authentication')))
    manager.run_preflight(SimpleNamespace(profile_path='fixture',profile=profile,labels=[],label_source_info={}))
    stage.modules.storage_thermal.enabled=False
    with patch('Modules.lvs_storage_thermal_runtime.inspect',side_effect=AssertionError('disabled probe')):
        assert preview(stage) is None


def run_thermal_execution_preparation_checks():
    profile,stage=fixture();manager=Mock();manager.sudo_noninteractive_ready.return_value=False
    passive=dict(status='DEFERRED',inspection_only=True,preparation_required=True,reasons=[])
    authoritative=dict(status='READY',configuration={},reasons=[])
    setup=SimpleNamespace(profile=profile);request=RunLaunchRequest('fixture',setup=setup)
    launcher=RunLaunchCoordinator(SimpleNamespace())
    with patch('Modules.lvs_storage_thermal_runtime.inspect',return_value=passive),patch('Modules.lvs_storage_thermal_runtime.preview',return_value=authoritative)as backend:
        denied=Mock(return_value=False)
        plans=launcher.prepare_execution(request,privilege_manager=manager,authorize=denied)
        refused=list(plans.values())[0]
        assert refused['status']=='BLOCKED' and not refused['inspection_only'] and not refused['preparation_required']
        denied.assert_called_once();backend.assert_not_called()
        manager.sudo_noninteractive_ready.return_value=True
        plans=launcher.prepare_execution(request,privilege_manager=manager,authorize=lambda:(_ for _ in ()).throw(AssertionError('cached readiness prompted')))
        assert list(plans.values())[0]['execution_ready'];backend.assert_called_once()
        with execution_scope(profile):assert execution_plan(stage)['execution_ready']
        with execution_scope(profile):assert execution_plan(stage)['status']=='BLOCKED'
        launcher.prepare_execution(request,privilege_manager=manager,authorize=None)
        stage.duration_seconds=61
        with execution_scope(profile):assert execution_plan(stage)['status']=='BLOCKED'
        stage.duration_seconds=60
        launcher.prepare_execution(request,privilege_manager=manager,authorize=None)
        profile.stages.append(deepcopy(stage))
        with execution_scope(profile):assert execution_plan(stage)['status']=='BLOCKED'
        profile.stages.pop();stage.enabled=False
        assert prepare(profile,manager,None)=={}
    stage.enabled=True
    with patch('Modules.lvs_storage_thermal_runtime.inspect',return_value=dict(status='BLOCKED',reasons=['missing runtime'])),patch('Modules.lvs_storage_thermal_runtime.preview')as backend:
        authorization=Mock();prepare(profile,manager,authorization);authorization.assert_not_called();backend.assert_not_called()
    errors=[]
    def worker():
        try:prepare(profile,manager,lambda:errors.append('prompt'))
        except RuntimeError:errors.append('blocked')
    t=threading.Thread(target=worker);t.start();t.join();assert errors==['blocked']
    _check_bounded_unmonitored_review()


def _check_bounded_unmonitored_review():
    from Modules.lvs_storage_thermal_execution import readiness_scope, release_preparation, unmonitored_requests
    from Modules.lvs_storage_thermal_runner import ThermalRunner
    from Modules.lvs_storage_thermal_stage import apply_profile_decisions, consent_text, decision_key, record_unmonitored_decision

    profile, stage = fixture()
    module = stage.modules.storage_thermal
    module.access_mode = 'shared_readonly_opt_in'
    module.budget_mode = 'automatic'
    repeated = deepcopy(stage)
    repeated.id = 's2'
    disabled = deepcopy(stage)
    disabled.enabled = False
    profile.stages.extend([repeated, disabled])
    monitored, missing, hot, failed = [f'wwn:disk-{name}' for name in ('monitored', 'missing', 'hot', 'failed')]
    readings = {monitored: dict(value_c=40, complete=True), missing: dict(value_c=None, complete=False, status='unavailable'),
                hot: dict(value_c=80, complete=False), failed: dict(value_c=None, complete=False, status='error')}
    rows = [dict(device_id=device, identity=dict(logical_sector=512, path=f'/dev/sd{index}'),
                 model='Fixture', internal=True, excluded_automatic=False, system_drive=False, eligible=True,
                 drive_class='hdd', reasons=[], sensors=[], holder_proofs=[], storage_ownership=[])
            for index, device in enumerate(readings)]
    manager = Mock()
    manager.sudo_noninteractive_ready.return_value = True
    runner = ThermalRunner('/dummy/fio', '/dummy/guard', targets=Mock(), temperature_reader=lambda row: readings[row['device_id']],
                           source=lambda: {}, budget=lambda: dict(memory_budget=2**30, fd_limit=128))
    with patch('Modules.lvs_storage_thermal_runtime.inspect', return_value=dict(status='DEFERRED')), \
         patch('Modules.lvs_storage_thermal_runtime.preview', side_effect=lambda config: runner.plan(config, rows, {'status': 'available'})) as inspect:
        plans = prepare(profile, manager, None)
    assert inspect.call_count == 4  # one probe and capped review per variant, reused for identical stages
    assert len(plans) == 1
    requests = unmonitored_requests(profile, plans)
    assert len(requests) == 2 and all(p['unmonitored_candidates'] == [missing] for p in requests)
    text = consent_text(requests)
    assert missing in text and monitored not in text and hot not in text and failed not in text

    def evaluated():
        receipt = profile._thermal_execution_preparation
        with readiness_scope(profile, receipt):
            result = [dict(runnable=True, issues=[], storage_thermal=preview(s)) for s in (stage, repeated)]
        apply_profile_decisions(profile, result)
        assert all(item['runnable'] and not item['issues'] for item in result)
        return [item['storage_thermal'] for item in result]

    for approved in (False, True):
        record_unmonitored_decision(profile, requests, approved)
        assert not unmonitored_requests(profile, plans)
        for plan in evaluated():
            assert plan['execution_permitted']
            assert plan['runnable_devices'] == ([monitored, missing] if approved else [monitored])
            assert plan['configuration']['monitoring'] == ('approved_unmonitored' if approved else 'required')
            if approved:
                assert plan['auxiliary_prediction'] == 'COMPLETED_WITH_WARNINGS'
                for field in ('storage_ownership', 'holder_proofs'):
                    changed = deepcopy(plan)
                    changed['targets'][1][field] = [{'changed': True}]
                    assert decision_key(plan) != decision_key(changed)
    repeated.duration_seconds += 1
    assert not any(p['execution_permitted'] for p in evaluated())
    release_preparation(profile)
    assert not hasattr(profile, '_thermal_consents')


def run_thermal_frontend_authorization_checks():
    from Modules.lvs_cli_privileged import PrivilegedCliAdapter
    from Modules.lvs_privileged import PrivilegedTelemetryManager
    from linux_validation_suite_tui import prompt_enhanced_telemetry
    manager = Mock()
    manager.review_thermal_source.return_value = 'Execution source SHA-256 fixture'
    settings = SimpleNamespace(privileged_helper_enabled=False)
    owner = SimpleNamespace(privileged_telemetry=manager, settings_manager=SimpleNamespace(settings=settings))
    for answer in ('n', 'y'):
        manager.reset_mock()
        owner._input = Mock(return_value=answer)
        with patch('os.geteuid',return_value=1000), patch('shutil.which',return_value='/usr/bin/sudo'), patch('sys.stdin.isatty',return_value=True), patch('sys.stdout', new_callable=io.StringIO) as out:
            PrivilegedCliAdapter(owner).prompt_at_launch()
        prompt = out.getvalue()
        assert 'telemetry' in prompt and 'Thermal Assist' in prompt
        assert manager.authorize_supported_features.call_count == (answer == 'y')
        manager.reset_mock()
        with patch('sys.stdin.isatty',return_value=True), patch('Modules.lvs_cli_input.TerminalInputAdapter.choose',return_value=answer), patch('sys.stdout', new_callable=io.StringIO) as out:
            prompt_enhanced_telemetry(owner)
        assert 'Thermal Assist' in out.getvalue()
        assert manager.authorize_supported_features.call_count == (answer == 'y')
    telemetry = PrivilegedTelemetryManager(settings)
    with patch.object(telemetry, '_sudo_noninteractive_ready', return_value=True), \
         patch.object(telemetry, '_prepare_session', side_effect=AssertionError('sudo reprompt')), \
         patch.object(telemetry, '_start_keepalive'), \
         patch('shutil.which', return_value='/usr/bin/sudo'), \
         patch('Modules.lvs_storage_thermal_transient.session_inputs', return_value={'source':{'digest':'pinned'},'commit':'','git_association':'absent'}):
        assert telemetry.enable_enhanced_telemetry()
        assert telemetry.thermal_session_inputs is None
        assert 'pinned' in telemetry.review_thermal_source()
        assert telemetry.authorize_supported_features()
        assert telemetry.thermal_session_inputs['source']['digest'] == 'pinned'
    settings=SimpleNamespace(privileged_helper_enabled=True)
    telemetry=PrivilegedTelemetryManager(settings)
    with patch('os.geteuid',return_value=1000),patch('shutil.which',return_value='/usr/bin/sudo'),patch.object(telemetry,'_sudo_noninteractive_ready',return_value=False),patch.object(telemetry,'_prepare_session',side_effect=AssertionError('background prompt')):
        assert not telemetry.ensure_ready(allow_prompt=False)

    from tempfile import TemporaryDirectory
    from Modules.linux_validation_suite_service import SuiteAppService
    inputs = dict(source={'digest': 'pinned'}, commit='', git_association='absent')
    with TemporaryDirectory() as root, patch(
            'Modules.lvs_storage_thermal_transient.session_inputs', return_value=inputs):
        from pathlib import Path
        service = SuiteAppService(settings_path=Path(root) / 'settings.json', orchestrator_factory=Mock())
        manager = service.privileged_telemetry
        with patch('os.geteuid', return_value=1000), patch('shutil.which', return_value='/usr/bin/sudo'), \
             patch('sys.stdin.isatty', return_value=True), \
             patch('Modules.lvs_cli_input.TerminalInputAdapter.choose', return_value='Y'), \
             patch.object(manager, '_sudo_noninteractive_ready', return_value=True) as sudo, \
             patch.object(manager, '_start_keepalive'), patch('sys.stdout', new_callable=io.StringIO) as out:
            prompt_enhanced_telemetry(service)
            assert 'Thermal Assist source approved' in out.getvalue()
            service.reload()
            assert service.privileged_telemetry is manager
            assert service.settings is manager.settings and service.settings.privileged_helper_enabled
            assert manager.thermal_session_inputs == inputs and manager.thermal_review_prompt() is None
            assert manager.thermal_startup_authorization['status'] == 'granted'
            sudo.return_value = False
            assert 'expired' in manager.thermal_review_prompt()
            with patch.object(manager, '_prepare_session', return_value=True):
                assert not manager.authorize_supported_features()
            assert manager.thermal_session_inputs is None
            assert manager.thermal_authorization == {
                'status': 'failed', 'reason': 'sudo validation could not be reused noninteractively'}
            assert manager.thermal_startup_authorization['status'] == 'granted'


def run_thermal_prepared_executor_checks():
    from pathlib import Path
    from Modules.lvs_run_executor import RunExecutor
    from Modules.lvs_run_metadata import RunMetadata
    from Modules.lvs_storage_thermal_stage import stage_config, apply_profile_decisions
    profile,stage=fixture()
    plan=dict(status='READY',configuration=stage_config(stage).to_dict(),requires_consent=False,backend={},devices=[],targets=[],reasons=[])
    manager=Mock();manager.sudo_noninteractive_ready.return_value=True
    seen=[]
    def execute(path,p,labels,metadata,**kwargs):
        result=preview(p.stages[0])
        entries=[dict(storage_thermal=result)]
        apply_profile_decisions(p,entries)
        seen.append(result['execution_ready'])
        assert result['execution_permitted']
        return Path('/tmp/synthetic-boundary-result')
    executor=RunExecutor(settings=SimpleNamespace(),profile_loader=None,orchestrator=SimpleNamespace(run=execute,dry_run=lambda *_:{'runnable':True}),default_run_metadata=lambda path:RunMetadata(),ensure_enhanced_telemetry_ready=lambda:False,run_heatsoak_if_requested=lambda *a,**k:True)
    setup=SimpleNamespace(profile=profile,labels=['CPU'])
    request=RunLaunchRequest(Path('fixture'),setup=setup)
    launcher=RunLaunchCoordinator(executor)
    before=deepcopy(profile)
    for capture in (False,True):
        with patch('Modules.lvs_storage_thermal_runtime.inspect',return_value=dict(status='DEFERRED')),patch('Modules.lvs_storage_thermal_runtime.preview',return_value=plan):
            launcher.prepare_execution(request,privilege_manager=manager,authorize=None)
        result=launcher.run_prepared_capture(request) if capture else launcher.run_prepared_direct(request)
    assert seen==[True,True]
    assert profile.stages==before.stages
    # A heatsoak cancellation consumes the ticket without launching anything.
    profile._thermal_execution_preparation={'stale':{}}
    executor.run_heatsoak_if_requested=lambda *a,**k:False
    assert launcher.run_prepared_direct(request) is None
    assert not hasattr(profile,'_thermal_execution_preparation')

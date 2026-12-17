"""Foreground review through production adapters; no privilege or device access."""
import asyncio
from contextlib import contextmanager, redirect_stdout
from copy import deepcopy
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch

from Modules.lvs_run_launch import RunLaunchCoordinator, RunLaunchRequest
from Modules.lvs_storage_thermal_execution import key, schedule, preparation_text, release_preparation, execution_scope
from Modules.lvs_storage_thermal_stage import stage_config
from smoke_tests.storage_thermal_execution_checks import fixture


def plan_for(stage, status='READY', ready=('disk-a',), excluded=()):
    return dict(status=status, execution_ready=True, backend=dict(status='available'), configuration=stage_config(stage).to_dict(),
                runnable_devices=list(ready), blocked_devices=list(excluded), partial_coverage=bool(excluded),
                targets=[dict(device_id=d, rate=dict(effective_iops=8, effective_bps=524288)) for d in ready],
                devices=[dict(device_id=d, selected=True, reasons=['fixture blocker']) for d in excluded], reasons=[])


def run_thermal_access_presentation_checks():
    from Modules.lvs_profile_report_text import storage_thermal_request_text, storage_thermal_access_help
    from Modules.lvs_storage_thermal_results import readiness_lines
    from smoke_tests.configuration_workflow_checks import Service, _source
    from smoke_tests.cli_configuration_checks import Host
    profile, stage = fixture();config = stage.modules.storage_thermal
    assert 'exclusive' in storage_thermal_request_text(config) and 'inactive physical SATA/SAS HDDs only' in storage_thermal_request_text(config)
    exclusive = plan_for(stage)
    config.access_mode = 'shared_readonly_opt_in';config.aggregate_iops_limit = 8;config.aggregate_bps_limit = 524288
    shared = plan_for(stage)
    assert 'experimental shared read-only' in storage_thermal_request_text(config)
    assert 'mounted or unmounted' in storage_thermal_request_text(config)
    lines = readiness_lines(dict(plan=[dict(enabled=True, storage_thermal=p) for p in (exclusive, shared)]))
    assert sum('Access contract:' in s for s in lines) == 2
    assert any('exclusive' in s for s in lines) and any('shared read-only' in s for s in lines)
    with TemporaryDirectory() as name:
        service = Service(Path(name));source = _source(service);before = source.read_bytes()
        p = service.create_profile_edit(source).profile;p.stages[0].modules.storage_thermal.enabled = True
        host = Host(service, ['']);out = io.StringIO()
        with redirect_stdout(out):host.profile_cli.configure_stage_workloads(p, 0, ['CPU'], run_only=True)
        assert storage_thermal_access_help() in out.getvalue() and source.read_bytes() == before
    before = deepcopy(profile)
    for p, expected in ((shared, 'ELIGIBLE TARGETS'),
                        (dict(shared, blocked_devices=['disk-b'], partial_coverage=True), 'PARTIAL COVERAGE'),
                        (dict(exclusive, status='BLOCKED', runnable_devices=[]), 'ZERO ELIGIBLE DRIVES'),
                        (dict(shared, backend=dict(status='unavailable',reasons=['fio unavailable'])), 'PREPARATION FAILED / UNAVAILABLE'),
                        (dict(exclusive, execution_ready=False), 'PREPARATION FAILED / UNAVAILABLE')):
        text = preparation_text(profile, {key(stage): p})
        assert expected in text and 'no workloads started' in text and '1. Continue' in text and '2. Return to setup' in text
    assert profile == before


def run_thermal_preparation_review_checks():
    profile, stage = fixture();request = RunLaunchRequest(Path('fixture'), setup=SimpleNamespace(profile=profile))
    launcher = RunLaunchCoordinator(Mock());plans = {key(stage): plan_for(stage)}
    for outcome in ('return', 'exception', 'interrupt', 'continue'):
        lease = Mock();profile._thermal_execution_preparation = dict(stages=schedule(profile), plans=plans, lease=lease)
        def review(text):
            assert 'disk-a' in text and 'planned 8 IOPS' in text
            if outcome == 'exception':raise RuntimeError('display failed')
            if outcome == 'interrupt':raise KeyboardInterrupt()
            return outcome == 'continue'
        try:accepted = launcher.review_execution(request, plans, review=review)
        except (RuntimeError, KeyboardInterrupt):assert outcome in ('exception', 'interrupt')
        else:assert accepted is (outcome == 'continue')
        if outcome == 'continue':
            lease.close.assert_not_called()
            with execution_scope(profile):pass
        lease.close.assert_called_once();assert not hasattr(profile, '_thermal_execution_preparation')
        release_preparation(profile);lease.close.assert_called_once()
    stage.modules.storage_thermal.enabled = False
    review = Mock(side_effect=AssertionError('disabled prompt'))
    assert launcher.review_execution(request, {}, review=review);review.assert_not_called()
    stage.modules.storage_thermal.enabled = True
    # Failure after startup must release the acquired hold and leave a blocked,
    # configuration-bound ticket, allowing a truthful primary-only continuation.
    lease = Mock();manager = Mock();manager.sudo_noninteractive_ready.return_value = False
    with patch('Modules.lvs_storage_thermal_runtime.inspect', return_value=dict(status='DEFERRED', on_demand_startup=True)), \
         patch('Modules.lvs_storage_thermal_transient.prepare_candidate', return_value=dict(stager_sha256='fixture', manifest_sha256='fixture')), \
         patch('Modules.lvs_storage_thermal_transient.approval_text', return_value='fixture approval'), \
         patch('Modules.lvs_storage_thermal_transient.start_and_hold', return_value=lease), \
         patch('Modules.lvs_storage_thermal_runtime.preview', side_effect=KeyError('incomplete response')):
        failed = launcher.prepare_execution(request, privilege_manager=manager, authorize=lambda:True)
    lease.close.assert_called_once();assert 'PREPARATION FAILED' in preparation_text(profile, failed)
    assert launcher.review_execution(request, failed, review=lambda text:True)
    with execution_scope(profile):pass
    lease = Mock();profile._thermal_execution_preparation = dict(stages=schedule(profile), plans=plans, lease=lease)
    stage.duration_seconds += 1
    def stale_review(text):
        assert 'PREPARATION FAILED' in text and 'ELIGIBLE TARGETS' not in text
        return True  # primary-only continuation; no stale preparation survives
    assert launcher.review_execution(request, plans, review=stale_review)
    lease.close.assert_called_once();assert not hasattr(profile, '_thermal_execution_preparation')
    stage.duration_seconds -= 1
    # Background review cannot prompt or discard a valid foreground hold.
    lease = Mock();profile._thermal_execution_preparation = dict(lease=lease);errors = []
    def background():
        try:launcher.review_execution(request, plans, review=review)
        except RuntimeError:errors.append(True)
    t = threading.Thread(target=background);t.start();t.join();assert errors == [True]
    review.assert_not_called();lease.close.assert_not_called();release_preparation(profile)


def _check_confidential_terminal_command():
    from Modules.lvs_storage_thermal_results import _rate_errors
    identity = {'major':259, 'minor':0, 'size_bytes':1048576}
    rate = {'block_size':65536, 'effective_iops':8}
    config = {'block_size':65536, 'duration_seconds':87, 'access_mode':'shared_readonly_opt_in'}
    policy = {'status':'verified', 'worker_uid':64130, 'worker_gid':64130}
    plan = {'backend':{'guard':{'path':'/trusted/guard'}, 'postexec_confidentiality':policy}}
    planned = {'identity':identity, 'rate':rate}
    witness = dict(contract_id='lvs.storage_thermal.postexec', version=1,
        pid=42, parent=41, uid=64130, gid=64130, dumpable=0,
        state_locked=True, thread_sync=True, target_deferred=True, major=259, minor=0, size=1048576)
    command = ['/trusted/guard','--confidential-fio-fd','15','64130','64130','259','0','1048576','65536','8','87']
    row = dict(device_id='fixture', pid=42, access_mode=config['access_mode'], effective_rate=rate,
               guard_evidence=dict(uid=64130, gid=64130, postexec_confidentiality=witness), command=command)
    assert not _rate_errors(row,config,planned,plan)
    assert _rate_errors(row,config,planned,{'backend':{} })
    for index, invalid in ((0,'/other/guard'),(1,'--fio-fd'),(9,'128'),(10,'90')):
        altered = list(command)
        altered[index] = invalid
        assert _rate_errors(dict(row,command=altered),config,planned,plan)
    assert _rate_errors(dict(row,guard_evidence=dict(uid=64130,gid=64130)),config,planned,plan)


def run_thermal_review_frontend_checks():
    _check_confidential_terminal_command()
    from Modules.lvs_cli_preflight_summary import compact_cli_preflight_summary
    from Modules.lvs_tui_run_setup_flow import prepared_run_readiness_text
    from Modules.lvs_cli_run_setup_review import RunSetupReviewLoopMixin
    from Modules.lvs_run_metadata import RunMetadata
    from Modules.lvs_service_models import FrontendActionSpec
    from Modules.lvs_storage_thermal_execution import prepare

    report = {'plan': [{'storage_thermal': {'reasons': ['internal fixture diagnostic']}}]}
    assert 'internal fixture diagnostic' not in compact_cli_preflight_summary(report)
    assert 'internal fixture diagnostic' not in prepared_run_readiness_text(SimpleNamespace(
        preflight_decision=SimpleNamespace(report=report)))

    approved = dict(commit='fixture-commit', source={'digest':'fixture-source'},
                    fio_sha256='fixture-fio', stager_sha256='fixture-stager',
                    compiler={'path':'/compiler', 'sha256':'fixture-compiler'})
    candidate = dict(approved, manifest_sha256='fixture-manifest', bundle='/tmp/fixture-evidence',
                     build={'compiler':approved['compiler']})

    import hashlib
    from Modules import lvs_storage_thermal_runtime as transport
    with TemporaryDirectory() as directory:
        base = Path(directory)
        root = base / 'runtime-instance'
        binaries = root / 'runtime/build'
        binaries.mkdir(parents=True)
        names = ('fio', 'storage_thermal_guard', 'storage_thermal_launch.so', 'storage_thermal_confidential.so')
        for name in names:
            (binaries / name).write_text(name)
        tools = {'runtime/build/' + name: hashlib.sha256(name.encode()).hexdigest() for name in names}
        plan = {'installed_runtime': {'runtime_mode': transport.TRANSIENT_MODE, 'root': str(root),
                                      'source': approved['source'], 'generation': 'a' * 32,
                                      'bootstrap_sha256': tools['runtime/build/storage_thermal_launch.so'],
                                      'verified_tools': dict(tools)}}
        _, stage = fixture()
        config = stage_config(stage)
        with patch.object(transport, 'TRANSIENT_BASE', base), patch.object(transport, '_inspect', return_value=plan), \
             patch.object(transport, 'owned_path', side_effect=Path), \
             patch('Modules.lvs_storage_thermal_launch.ready', return_value=False), \
             patch('Modules.lvs_storage_thermal_launch.prepare') as load:
            expected = dict(candidate, tools=tools)
            assert transport.preview(config, expected_runtime=expected)['execution_ready']
            load.assert_called_once_with(binaries, allow_build=False)
            load.reset_mock()
            plan['installed_runtime']['verified_tools']['runtime/build/storage_thermal_guard'] = 'changed'
            try:
                transport.preview(config, expected_runtime=expected)
            except ValueError as exc:
                assert 'Runtime tools differ' in str(exc)
            else:
                raise AssertionError('Unapproved guard accepted')
            load.assert_not_called()

    @contextmanager
    def runtime(stage, lease, coverage='ready', startup=False, inputs=approved):
        lease.generation = 'a' * 32
        plan = dict(plan_for(stage), installed_runtime=dict(runtime_mode='lvs.thermal.transient.data.v1',
                                                            generation=lease.generation))
        plan['backend']['fio'] = {'sha256':approved['fio_sha256']}
        if coverage == 'partial':
            plan.update(blocked_devices=['disk-b'],partial_coverage=True)
        elif coverage == 'zero':
            plan.update(status='BLOCKED',runnable_devices=[])
        elif coverage == 'recovery':
            plan.update(status='BLOCKED',runnable_devices=[],eligibility_status='ELIGIBLE',reasons=['unresolved recovery obligation'])
        with patch('Modules.lvs_storage_thermal_runtime.inspect', return_value=dict(status='DEFERRED', on_demand_startup=startup)), \
             patch('Modules.lvs_storage_thermal_transient.session_inputs', return_value=inputs), \
             patch('Modules.lvs_storage_thermal_transient.prepare_candidate', return_value=candidate), \
             patch('Modules.lvs_storage_thermal_transient.start_and_hold', return_value=lease) as start, \
             patch('Modules.lvs_storage_thermal_runtime.preview', return_value=plan,
                   side_effect=OSError('fixture inspection failure') if coverage=='failure' else None) as preview, \
             patch('Modules.lvs_storage_thermal_transient.Hold', return_value=lease):
            yield start, preview

    for authorization, inputs, sudo_ready in (
            (None, approved, True), (approved, dict(approved, stager_sha256='changed'), True),
            (approved, approved, False)):
        profile, stage = fixture()
        manager = Mock(thermal_session_inputs=authorization)
        manager.sudo_noninteractive_ready.return_value = sudo_ready
        with runtime(stage, Mock(), startup=True, inputs=inputs) as (start, preview):
            plans = prepare(profile, manager, Mock(side_effect=AssertionError('unexpected prompt')), session_only=True)
        assert all(p['status']=='BLOCKED' for p in plans.values())
        start.assert_not_called()
        preview.assert_not_called()

    profile, stage = fixture()
    manager = Mock(thermal_session_inputs=approved)
    manager.sudo_noninteractive_ready.side_effect = [True, False]
    with runtime(stage, Mock(), startup=True) as (start, preview):
        plans = prepare(profile, manager, Mock(side_effect=AssertionError('unexpected prompt')), session_only=True)
    assert 'credentials expired' in next(iter(plans.values()))['operator_reason']
    start.assert_not_called()
    preview.assert_not_called()

    from Modules.lvs_storage_thermal_transient import PreparationUnavailable
    manager.sudo_noninteractive_ready.side_effect = None
    manager.sudo_noninteractive_ready.return_value = True
    with runtime(stage, Mock(), startup=True) as (start, preview):
        start.side_effect = PreparationUnavailable('Legacy installation requires review', 'protected unit detail')
        plans = prepare(profile, manager, Mock(side_effect=AssertionError('unexpected prompt')), session_only=True)
    failed = next(iter(plans.values()))
    assert failed['operator_reason'] == 'Legacy installation requires review'
    assert 'protected unit detail' in failed['preparation_diagnostic']
    assert 'protected unit detail' not in preparation_text(profile, plans)
    preview.assert_not_called()

    from Modules import lvs_storage_thermal_transient as transient
    from Modules.lvs_storage_thermal_execution import confirmation_summary
    stderr = 'Traceback (most recent call last):\n' + 'private path\n' * 200 + transient.LEGACY_BLOCK
    report = Mock()
    report.save_cli_diagnostics_report.return_value = Path('saved-diagnostics')
    launcher = RunLaunchCoordinator(Mock(), profile_reports=report)
    request = RunLaunchRequest.from_setup(SimpleNamespace(profile=profile, labels=['CPU'],
        profile_path=Path('fixture'), metadata=RunMetadata(), heatsoak_minutes=0))
    with runtime(stage, Mock(), startup=True) as (start, preview), \
         patch.object(transient, 'tool', side_effect=lambda name: '/usr/bin/' + name), \
         patch.object(transient.subprocess, 'run', return_value=SimpleNamespace(returncode=1, stderr=stderr)):
        start.side_effect = lambda approved: transient.start(dict(approved, bundle='fixture', manifest_sha256='a' * 64))
        plans = launcher.prepare_execution(request, privilege_manager=manager, session_only=True)
    preview.assert_not_called()
    for rendered in (preparation_text(profile, plans), confirmation_summary(profile, plans)):
        assert 'administrator verification' in rendered and 'saved-diagnostics' in rendered
        assert 'Traceback' not in rendered and 'private path' not in rendered
    assert stderr in report.save_cli_diagnostics_report.call_args.args[3]['tracebacks'][0]

    class Cli(RunSetupReviewLoopMixin):pass

    from Modules.lvs_privileged import PrivilegedTelemetryManager

    for answer, startup_grant in (('u', True), ('b', True), ('u', False)):
        profile, stage = fixture()
        lease = Mock()
        setup = SimpleNamespace(profile_path=Path('fixture'), profile=profile, labels=['CPU'],
                                metadata=RunMetadata(), heatsoak_minutes=0)
        app = Cli()
        manager = PrivilegedTelemetryManager(SimpleNamespace(privileged_helper_enabled=startup_grant))
        if startup_grant:
            manager.thermal_session_inputs = approved
        app.privileged_telemetry = manager
        app.run_launcher = RunLaunchCoordinator(Mock())
        action = FrontendActionSpec('u','run_selected')
        controller = Mock()
        controller.overview_text.return_value = 'Run setup'
        controller.action_specs.return_value = [action]
        controller.action_for_choice.return_value = action
        controller.is_cancel_choice.side_effect = lambda choice: choice == 'b'
        controller.handle_action.return_value = setup.metadata
        keys = iter(('u', answer) if startup_grant else ('u', '1', answer))
        app._input = lambda prompt: next(keys)
        with runtime(stage, lease, startup=True) as (start, preview), redirect_stdout(io.StringIO()) as out, \
             patch.object(manager, 'sudo_noninteractive_ready', return_value=True), \
             patch.object(manager, 'enable_enhanced_telemetry', return_value=True) as authorize, \
             patch.object(manager, 'start_keepalive'):
            result = app._run_setup_review_loop(controller, setup, profile, ['CPU'])
        assert (result is not None) == (answer == 'u')
        assert 'Thermal Assist, stage 1 — ready:' in out.getvalue()
        assert 'fixture-manifest' not in out.getvalue()
        start.assert_called_once()
        preview.assert_called_once()
        assert authorize.call_count == (0 if startup_grant else 1)
        if result is not None:
            assert next(iter(profile._thermal_execution_preparation['plans'].values()))['authorization']['status'] == 'granted'
        with execution_scope(profile):pass
        lease.close.assert_called_once()

    profile, stage = fixture()
    stage.modules.cpu.enabled = False
    lease = Mock()
    setup = SimpleNamespace(profile_path=Path('fixture'), profile=profile, labels=['Storage'],
                            metadata=RunMetadata(), heatsoak_minutes=0)
    app = Cli()
    app.privileged_telemetry = Mock(thermal_session_inputs=approved)
    app.privileged_telemetry.sudo_noninteractive_ready.return_value = True
    app.run_launcher = RunLaunchCoordinator(Mock())
    controller = Mock()
    controller.action_specs.return_value = [FrontendActionSpec('u', 'run_selected')]
    controller.action_for_choice.return_value = controller.action_specs.return_value[0]
    controller.is_cancel_choice.return_value = False
    controller.handle_action.return_value = setup.metadata
    app._input = Mock(return_value='u')
    def preflight(*_):
        from Modules.lvs_storage_thermal_execution import execution_plan
        plan = execution_plan(stage)
        return SimpleNamespace(preflight_action=SimpleNamespace(blocked=plan is not None, report_dir=None))
    app.run_flow = SimpleNamespace(prepare_setup_run=preflight)
    with runtime(stage, lease, 'zero', startup=True), redirect_stdout(io.StringIO()) as out:
        assert app._run_setup_review_loop(controller, setup, profile, ['Storage'], readiness=object()) is None
    assert app._input.call_count == 2
    assert 'cannot run' in out.getvalue()
    lease.close.assert_called_once()
    assert not hasattr(profile, '_thermal_execution_preparation')

    try:
        from textual.app import App as TextualApp
        from textual.widgets import Input, Label, ListItem, ListView
        from Modules.lvs_tui_app import LinuxValidationSuiteTui
        from Modules.lvs_tui_event_adapter import TuiEventAdapterMixin
        from Modules.lvs_tui_run_execution_adapter import TuiRunExecutionAdapterMixin
        from Modules.lvs_tui_run_setup_adapter import TuiRunSetupAdapterMixin
    except ModuleNotFoundError as exc:
        if exc.name != 'textual':
            raise
        return

    class App(TuiRunExecutionAdapterMixin, TextualApp):
        BINDINGS = [('u','run_selected','Run'), ('escape','cancel_setup_input','Cancel')]
        confirm_run = LinuxValidationSuiteTui.confirm_run
        action_cancel_setup_input = TuiEventAdapterMixin.action_cancel_setup_input
        _commit_setup_input = TuiEventAdapterMixin._commit_setup_input
        _clear_setup_input = TuiEventAdapterMixin._clear_setup_input
        _apply_input_state = LinuxValidationSuiteTui._apply_input_state
        _apply_input_reset_state = LinuxValidationSuiteTui._apply_input_reset_state
        on_list_view_selected = TuiEventAdapterMixin.on_list_view_selected
        _select_run_setup_action = TuiRunSetupAdapterMixin._select_run_setup_action
        setup_actions = [FrontendActionSpec('x', 'unused'), FrontendActionSpec('u', 'run_selected')]
        def compose(self):
            yield ListView(ListItem(Label('Other setting')), ListItem(Label('Review and run')))
            yield Input(id='setup-input', disabled=True)
        def _focus_items(self):self.query_one(ListView).focus()
        def _handle_sync_run_setup_action(self, action):pass
        def _prepare_run_confirmation_flow(self, **kwargs):
            from Modules.lvs_storage_thermal_execution import execution_plan
            if self.blocked_only and execution_plan(self.run_setup.profile.stages[0]) is not None:
                return SimpleNamespace(preflight_action=SimpleNamespace(blocked=True, report_dir=None))
            return self.flow
        def _prepared_run_readiness_text(self, flow):return 'Primary fixture ready'
        def _set_detail(self, value):self.detail=value
        def _set_status(self, value):self.operator_status=value
        def _start_confirmed_run(self):self.run_in_progress=True
        @contextmanager
        def suspend(self):
            assert self.expect_suspension
            self.suspensions += 1
            yield

    async def tui():
        async def wait_for_review(app):
            # Drive the headless pilot while its worker finishes. This avoids
            # depending on one cross-thread wakeup of an otherwise idle loop.
            async def poll():
                while not app._thermal_preparation_task.done():
                    await asyncio.sleep(.01)
            await asyncio.wait_for(poll(), 5)
            app._thermal_preparation_task.result()

        for answer, coverage in (('enter','ready'), ('authorize','ready'), ('authorize-password','ready'),
                                 ('proceed-limited','partial'), ('escape','partial'), ('escape','zero'),
                                 ('escape','failure'), ('escape','recovery'), ('blocked','zero'),
                                 ('cancel-preparation','ready')):
            profile, stage = fixture()
            lease=Mock()
            needs_authorization = answer in ('authorize', 'authorize-password')
            manager = PrivilegedTelemetryManager(SimpleNamespace(privileged_helper_enabled=not needs_authorization))
            if not needs_authorization:
                manager.thermal_session_inputs = approved
            path=Path('fixture')
            setup=SimpleNamespace(profile_path=path, profile=profile, heatsoak_minutes=0)
            app=App()
            app.expect_suspension = answer == 'authorize-password'
            app.suspensions = 0
            app.blocked_only = answer == 'blocked'
            if app.blocked_only:
                stage.modules.cpu.enabled = False
            app.run_setup=setup
            app.view_mode='setup'
            app.selected_profile=SimpleNamespace(path=path,name='fixture')
            app.confirm_run=False
            app.run_in_progress=False
            app.service=SimpleNamespace(run_launcher=RunLaunchCoordinator(Mock()), privileged_telemetry=manager,
                setup_action_specs=lambda s:[FrontendActionSpec('u','run_selected')],
                run_setup_summary_text=lambda setup:'Run setup')
            app.flow=SimpleNamespace(launch_request=RunLaunchRequest(path,setup=setup),
                preflight_action=SimpleNamespace(blocked=False), preflight_decision=SimpleNamespace(report={}))
            entered = threading.Event()
            resume = threading.Event()
            def delayed_candidate():
                entered.set()
                assert resume.wait(5)
                return candidate
            credentials = not app.expect_suspension
            def enable_telemetry():
                nonlocal credentials
                credentials = True
                return True
            with runtime(stage,lease,coverage,startup=coverage=='ready') as (start, _), \
                 patch.object(manager, 'sudo_noninteractive_ready', side_effect=lambda: credentials), \
                 patch.object(manager, 'enable_enhanced_telemetry', side_effect=enable_telemetry) as authorize, \
                 patch.object(manager, 'start_keepalive'), \
                 patch('builtins.input',side_effect=AssertionError('terminal prompt')):
                async with app.run_test(size=(100,36)) as pilot:
                    if answer == 'cancel-preparation':
                        with patch('Modules.lvs_storage_thermal_transient.prepare_candidate', side_effect=delayed_candidate):
                            await pilot.press('u')
                            try:
                                async def wait_for_build():
                                    while not entered.is_set():
                                        await asyncio.sleep(.005)
                                await asyncio.wait_for(wait_for_build(), 5)
                                await pilot.press('escape')
                                assert app._thermal_review_cancelled
                            finally:
                                resume.set()
                            await wait_for_review(app)
                        start.assert_not_called()
                        assert not app.confirm_run and not app.run_in_progress
                        assert not hasattr(profile, '_thermal_execution_preparation')
                        assert 'cancelled' in app.detail
                        continue
                    if answer == 'enter':
                        app.query_one(ListView).focus()
                        await pilot.press('down', 'up', 'down', 'enter')
                    else:
                        await pilot.press('u')
                    if needs_authorization:
                        assert app.pending_input_field == '__thermal_authorization'
                        assert 'fixture-source' in app.detail
                        app.query_one(Input).value = '1'
                        await app._commit_setup_input()
                        authorize.assert_called_once()
                        assert app.suspensions == int(app.expect_suspension)
                    await wait_for_review(app)
                    if answer == 'blocked':
                        assert not app.confirm_run and not app.run_in_progress
                        assert 'cannot run' in app.detail
                        assert 'Retry Thermal Assist preparation' in app.detail and 'Proceed with' not in app.detail
                        await pilot.press('escape')
                        assert not hasattr(profile, '_thermal_execution_preparation')
                        continue
                    assert not app.run_in_progress and app.confirm_run, app.detail
                    assert len(app.screen_stack)==1 and 'Thermal Assist, stage 1' in app.detail
                    assert 'fixture-manifest' not in app.detail
                    if answer == 'proceed-limited':
                        assert 'Proceed with the coverage shown' in app.detail and app.pending_input_field == '__thermal_limited'
                        app.query_one(Input).value = '1'
                        await app._commit_setup_input()
                    else:
                        await pilot.press('u' if needs_authorization else answer)
                    should_run = needs_authorization or answer in ('enter', 'proceed-limited')
                    assert app.run_in_progress == should_run
                    assert not app.confirm_run
                    if should_run:
                        lease.close.assert_not_called()
                        with execution_scope(profile):pass
                    if coverage in ('ready','partial'):lease.close.assert_called_once()
                    else:lease.close.assert_not_called()
                    assert not hasattr(profile, '_thermal_execution_preparation')
    asyncio.run(asyncio.wait_for(tui(), timeout=15))

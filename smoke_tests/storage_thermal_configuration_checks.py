"""Guided CLI/TUI configuration; private fixtures only, no host authorization/I/O."""
from contextlib import redirect_stdout
from copy import deepcopy
from dataclasses import asdict
import io
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from Modules.lvs_storage_thermal import ThermalConfig, stage_config, pilot_rate
from Modules.lvs_storage_thermal_configuration import fields, apply, automatic_limits, drive_label
from Modules.lvs_storage_thermal_execution import prepare, execution_scope, execution_plan, key
from Modules.lvs_service_models import ProfileEditState
from smoke_tests.configuration_workflow_checks import Service, _source
from smoke_tests.storage_thermal_execution_checks import fixture


def rows():
    return [dict(device_id=f'wwn:private-{i}', model=f'Example {kind}', identity=dict(size_bytes=2**40),
                 drive_class=kind, internal=True, system_drive=False, eligible=True, reasons=[])
            for i,kind in enumerate(('hdd','ssd','nvme'))]


def passive_inventory(root):
    from Modules.lvs_storage_thermal_targets import ThermalTargets
    root = root / 'inventory'
    root.mkdir()
    devices = root / 'block'
    devices.mkdir()
    dev = root / 'dev'
    dev.mkdir()
    for i, (model, wwid) in enumerate((
        ('Example hdd', 'private-0'), ('Example ssd', 'private-1'),
        ('Example nvme', 'private-2'), ('Example system', 'system'),
    )):
        name = f'nvme0n{i}'
        node = devices / name
        for folder in ('device', 'queue', 'slaves', 'holders'):
            (node / folder).mkdir(parents=True)
        for key, value in {'wwid': wwid, 'device/model': model, 'dev': f'259:{i}',
                           'removable': '0', 'size': str(2**31),
                           'queue/logical_block_size': '512'}.items():
            (node / key).write_text(value)
        (dev / name).touch()
    targets = ThermalTargets(sys_class=devices, dev_root=dev, hwmon=root / 'hwmon', udev=root / 'udev')
    targets.topology_complete = True
    targets.swap_sources = []
    return targets


def reject(call):
    try:call()
    except ValueError:return
    raise AssertionError('invalid configuration accepted')


def run_thermal_guided_configuration_checks():
    with TemporaryDirectory() as directory:
        service=Service(Path(directory));source=_source(service);before=source.read_bytes()
        edit=service.create_profile_edit(source);stage=edit.profile.stages[0];old=deepcopy(stage)
        edit.profile.menu_description='Operator-authored description'
        edit.labels[0]=stage.display_label='Custom stage label'
        def change(k,v):return apply(edit,0,'thermal_ui_'+k,v,service.validator,rows())
        assert old.modules.storage_thermal.access_mode=='exclusive'
        assert old.modules.storage_thermal.budget_mode=='manual'
        change('enabled','true');m=edit.profile.stages[0].modules.storage_thermal
        assert m.enabled and m.access_mode=='shared_readonly_opt_in' and m.budget_mode=='automatic'
        assert m.monitoring=='required' and not stage_config(edit.profile.stages[0]).system_device_ids
        assert set(stage_config(edit.profile.stages[0]).to_dict())==set(ThermalConfig().to_dict())
        assert [f.key for f in fields(edit.profile.stages[0])]==['thermal_ui_'+k for k in ('enabled','targets','intensity','system','protection','advanced','stop')]
        change('stop','115');change('warning','105')
        c=stage_config(edit.profile.stages[0])
        assert (c.temperature_limit_c, c.temperature_warning_c) == (115, 105)
        for section in ('thermal','thermal_advanced','thermal_drives','thermal_per_drive'):
            for f in fields(edit.profile.stages[0],section,rows()):
                assert 'JSON' not in f.label
                if section == 'thermal_drives':
                    assert f.label.endswith(f.attribute.removeprefix('drive:'))
        change('drive:wwn:private-0','true');change('drive:wwn:private-2','true')
        change('percent:wwn:private-2','25')
        change('rate_mode','advanced');change('iops','8');change('mib','0.5')
        assert stage_config(edit.profile.stages[0]).bandwidth_bytes_per_second==524288
        change('intensity','25') # Normal percentage selection exits custom mode.
        c=stage_config(edit.profile.stages[0]);assert c.rate_mode=='percent' and c.iops is None and c.intensity_percent==25
        visible = {f.attribute for f in fields(edit.profile.stages[0], 'thermal_advanced')}
        assert not visible & {'aggregate_iops', 'aggregate_mib', 'iops', 'mib', 'system_intensity'}
        change('manual_caps','80 / 5')
        visible = {f.attribute for f in fields(edit.profile.stages[0], 'thermal_advanced')}
        assert {'aggregate_iops', 'aggregate_mib'} <= visible
        assert stage_config(edit.profile.stages[0]).aggregate_bps_limit==5242880
        for k,v in [('intensity','101'),('intensity','true'),('block_kib','3'),('block_kib','12'),('warning','NaN'),
                    ('mib','Infinity'),('aggregate_mib','0.00000001'),('system','true'),('protection','optional'),('targets','bogus')]:
            snapshot=deepcopy(edit.profile);reject(lambda:change(k,v));assert edit.profile==snapshot,(k,v)
        snapshot=deepcopy(edit.profile)
        reject(lambda:apply(edit,0,'thermal_ui_drive:wwn:private-1','true',service.validator,
                            [dict(rows()[1],system_drive=True)]));assert edit.profile==snapshot
        assert 'System' in drive_label(dict(rows()[0],system_drive=None))
        assert '1024 GiB' in drive_label(rows()[0])
        edit.profile.stages[0].modules.storage_thermal._system_device_ids=['untrusted-private-intent']
        change('enabled','true');assert not stage_config(edit.profile.stages[0]).system_device_ids
        # Authoring serializes intent, never resolved budgets or private authorization.
        edit.profile.stages[0].modules.storage_thermal._resolved_aggregate_limits=(8,524288)
        saved=service.save_profile_copy_selection(service.create_profile_copy_selection(edit,mode='save_as'),'Guided')
        data=saved.profile_path.read_text()
        assert 'automatic' in data and '_resolved' not in data and '_system_device_ids' not in data
        loaded=service.profile_loader.load_profile(saved.profile_path)
        assert stage_config(loaded.stages[0]).aggregate_iops_limit==1
        restored = stage_config(loaded.stages[0])
        assert (restored.temperature_limit_c, restored.temperature_warning_c) == (115, 105)
        assert source.read_bytes()==before and edit.profile.menu_description=='Operator-authored description'
        assert edit.profile.stages[0].display_label=='Custom stage label'


def run_thermal_system_review_checks():
    from Modules.lvs_storage_thermal_execution import confirm_system_execution, readiness_scope, schedule
    from Modules.lvs_storage_thermal_runtime import TRANSIENT_MODE

    with TemporaryDirectory() as directory:
        service = Service(Path(directory))
        source = _source(service)
        before = source.read_bytes()
        edit = service.create_profile_edit(source)
        system = dict(rows()[0], system_drive=True, topology_complete=True)
        drive = system['device_id']
        def change(name, value, *, run_only=True, record=system):
            apply(edit, 0, 'thermal_ui_' + name, value, service.validator, (record,), run_only=run_only)
        change('enabled', 'true')
        change('stop', '45')
        reject(lambda: change('drive:' + drive, 'system', run_only=False))
        reject(lambda: change('drive:' + drive, 'system', record=dict(system, topology_complete=False)))
        edit.profile.stages[0].modules.storage_thermal.device_ids = ['wwn:old-individual-selection']
        passive = dict(system, topology_complete=False, mount_namespace_unverified_only=True)
        assert fields(edit.profile.stages[0], 'thermal_drives', (passive,), run_only=True)[0].options == ('false', 'system')
        assert fields(edit.profile.stages[0], 'thermal_drives', (passive,))[0].options == ('false',)
        reject(lambda: change('drive:' + drive, 'system', record=dict(passive, system_drive=None)))
        change('drive:' + drive, 'system', record=passive)
        stage = edit.profile.stages[0]
        cfg = stage_config(stage)
        assert cfg.device_ids == cfg.system_device_ids == [drive] and cfg.control_plane_colocation and cfg.system_swap
        saved = service.profile_loader.profile_payload(edit.profile)
        thermal = saved['stages'][0]['modules']['storage_thermal']
        assert not {'system_device_ids', 'control_plane_colocation', 'system_swap'} & thermal.keys()
        assert thermal['temperature_limit_c'] == 45 and source.read_bytes() == before
        proof = dict(contract='shared_system_readonly_v1', physical_id=drive, device_ids=[drive],
                     colocated=True, swap=True, worker_uid=64000, worker_gid=64000,
                     operator_uid=1000, topology_generation='f' * 64)
        resolved = pilot_rate(cfg, drive, 'hdd', system=True)
        row = dict(system, rate=resolved, system_authorization=proof)
        assert automatic_limits(cfg, {'targets': [row]}) == (7, 458752)
        assert automatic_limits(cfg, {'targets': [dict(row, system_authorization={})]}) is None
        assert automatic_limits(cfg, {'targets': [dict(row, system_authorization=dict(proof, swap=False))]}) is None
        from Modules.lvs_storage_thermal_execution import swap_review_text
        assert '/swapfile (file)' in swap_review_text(dict(row, system_authorization=dict(
            proof, swap_sources=[dict(path='/swapfile', kind='file')])))
        plan = dict(status='READY', configuration=cfg.to_dict(), runnable_devices=[drive],
                    installed_runtime=dict(runtime_mode=TRANSIENT_MODE, generation='generation'))
        plans = {key(stage): plan}
        lease = Mock()
        lease.is_current.return_value = True
        profile = edit.profile
        receipt = dict(stages=schedule(profile), plans=deepcopy(plans), lease=lease)
        profile._thermal_execution_preparation = receipt
        with readiness_scope(profile, receipt):
            assert execution_plan(stage)['status'] == 'READY'
        with readiness_scope(profile, receipt, execution=True):
            assert execution_plan(stage)['status'] == 'BLOCKED'
        assert confirm_system_execution(profile, plans)
        with readiness_scope(profile, receipt, execution=True):
            assert execution_plan(stage)['status'] == 'READY'
        receipt['plans'][key(stage)]['installed_runtime']['generation'] = 'replacement'
        with readiness_scope(profile, receipt, execution=True):
            assert execution_plan(stage)['status'] == 'BLOCKED'
        lease.is_current.return_value = False
        assert not confirm_system_execution(profile, receipt['plans'])


def run_thermal_guided_cli_checks():
    from Modules.lvs_cli_compat import BackRequested
    from Modules.lvs_cli_run_setup_prompts import RunSetupPromptMixin
    from Modules.lvs_profile_cli_editor import ProfileCliEditor
    from Modules.lvs_stage_configuration import stage_settings
    with TemporaryDirectory() as directory:
        service=Service(Path(directory));source=_source(service);before=source.read_bytes()
        p=service.create_profile_edit(source).profile
        folder=len([f for f in stage_settings(p.stages[0],service.profile_editor) if not f.key.startswith('thermal_')])+1
        # Real operator menu: folder, enable, physical picker, select NVMe, back,
        # percentage, advanced read size, back twice, leave workload screen.
        answers=iter([str(folder),'1','2','2','6','3','2','b','3','25','6','4','64','7','1','25','b','b','b','b'])
        host=SimpleNamespace(profile_editor=service.profile_editor,profile_edit_controller=service.profile_edit_controller,
                             profile_save=service.profile_save,_input=lambda _:next(answers))
        output=io.StringIO()
        targets = passive_inventory(Path(directory))
        with patch('Modules.lvs_storage_thermal_targets.ThermalTargets', return_value=targets), \
             patch.object(targets, 'topology', return_value=(set(), {'nvme0n3'}, [])), \
             patch.object(targets, 'shared_holders', side_effect=AssertionError('configuration attempted shared proof')), \
             redirect_stdout(output):
            ProfileCliEditor(host).configure_stage_workloads(p,0,['fixture'],run_only=True)
        m=p.stages[0].modules.storage_thermal
        assert m.enabled and m.device_ids==['wwn:private-2'] and m.intensity_percent==25
        assert m.per_device_percent == {'wwn:private-2': 25}
        assert m.access_mode=='shared_readonly_opt_in' and m.budget_mode=='automatic'
        assert 'Example nvme' in output.getvalue() and 'MiB/s' in output.getvalue()
        assert 'wwn:private-2' in output.getvalue() and 'JSON' not in output.getvalue()
        assert source.read_bytes()==before
        answers = iter([str(folder), '2', '6', '4', '2', 'b', 'b', 'b'])
        with (patch('Modules.lvs_storage_thermal_targets.ThermalTargets', return_value=targets),
              patch.object(targets, 'topology', return_value=(set(), {'nvme0n3'}, [])),
              redirect_stdout(output)):
            ProfileCliEditor(host).configure_stage_workloads(p, 0, ['fixture'], run_only=True)
        assert stage_config(p.stages[0]).system_device_ids == ['wwn:system']
        assert source.read_bytes() == before
        answers = iter([str(folder), '2', '6', 'b', 'b'])
        with patch('Modules.lvs_storage_thermal_targets.ThermalTargets', return_value=targets), \
             patch.object(targets, 'topology', side_effect=OSError('private inventory detail')), \
             redirect_stdout(output):
            ProfileCliEditor(host).configure_stage_workloads(p, 0, ['fixture'], run_only=True)
        assert 'Unable to read the passive drive inventory' in output.getvalue()
        assert 'private inventory detail' not in output.getvalue()

        quick = Path(__file__).resolve().parents[1] / 'profiles/Quick Test.json'
        original = quick.read_bytes()
        profile = service.create_run_setup(quick).profile

        class Prompts(RunSetupPromptMixin):
            profile_cli = Mock()

            def _input(self, _prompt):
                answer = next(answers)
                if answer is None:
                    raise BackRequested()
                return answer

        answers = iter(['3', '2', '3', None, '1', '1', None, '2', '91', 'b', '5', '1', '2', 'b', '4'])
        prompts = Prompts()
        with redirect_stdout(output):
            prompts._run_overrides_menu(profile)
        assert [s.enabled for s in profile.stages[:3]] == [True, False, False]
        assert [s.duration_seconds for s in profile.stages[:2]] == [90, 91]
        assert [call.args[1] for call in prompts.profile_cli.configure_stage_workloads.call_args_list] == [0, 1]
        assert quick.read_bytes() == original
        for stage in profile.stages[:3]:
            stage.modules.storage_thermal.enabled = True
            stage.modules.storage_thermal.access_mode = 'shared_readonly_opt_in'
            stage.modules.storage_thermal.budget_mode = 'automatic'
        profile.stages[1].enabled = True
        answers = iter(['6', '2', '4'])
        with patch('Modules.lvs_cli_run_setup_prompts.drive_choices',
                   return_value=[dict(rows()[0], system_drive=True, topology_complete=True)]), redirect_stdout(output):
            prompts._run_overrides_menu(profile)
        assert [stage_config(s).system_device_ids for s in profile.stages[:3]] == [
            ['wwn:private-0'], ['wwn:private-0'], (),
        ]
        from dataclasses import replace
        from Modules.lvs_tui_run_setup_flow import run_setup_passthrough_callbacks
        from Modules.lvs_storage_thermal_configuration import run_system_drive_summary
        setup = service.create_run_setup(quick)
        setup.profile = profile
        manager = service.run_setup_manager
        manager.environment_mode_label_provider = lambda: 'Production'
        action = next(a for a in manager.setup_action_specs(setup) if a.key == 'i')
        assert action.action == 'system_drive_picker' and 'Included in 2/2' in action.detail
        assert 'Thermal Assist system drive: Included in 2/2' in manager.run_setup_summary_text(setup)
        assert 'Thermal Assist system drive: Included in 2/2' in manager.run_setup_overview_text(setup)
        callbacks = replace(run_setup_passthrough_callbacks(service, lambda _: None),
                            system_drive=prompts._configure_run_system_drive)
        controller = service.create_run_setup_action_controller(callbacks)
        with patch('Modules.lvs_cli_run_setup_prompts.drive_choices',
                   return_value=[dict(rows()[0], system_drive=True, topology_complete=True)]), redirect_stdout(output):
            answers = iter(['1'])
            controller.handle_action(setup, action)
            assert 'Excluded in all 2' in run_system_drive_summary(profile)
            answers = iter(['2'])
            controller.handle_action(setup, action)
        assert 'Included in 2/2' in run_system_drive_summary(profile)
        assert 'wwn:private-0' in manager.run_setup_overview_text(setup)
        # Reapplying the current group, enabled state or shared provider must
        # preserve the authorization and manual caps, even after run review.
        selected = ProfileEditState(quick, deepcopy(profile), list(setup.labels))
        selected.profile.stages[0].modules.storage_thermal.budget_mode = 'manual'
        module = selected.profile.stages[0].modules.storage_thermal
        module.aggregate_iops_limit, module.aggregate_bps_limit = 128, 8388608
        expected = stage_config(selected.profile.stages[0]).to_dict()
        for name, value in [('enabled', 'true'), ('targets', 'all_internal'),
                            ('provider', 'shared_readonly_opt_in')]:
            assert apply(selected, 0, 'thermal_ui_'+name, value, service.validator, run_only=True) == 'Unchanged'
            assert stage_config(selected.profile.stages[0]).to_dict() == expected
        for name, value in [('enabled', 'false'), ('targets', 'ssd'), ('provider', 'exclusive'), ('system', 'false')]:
            changed = deepcopy(selected)
            message = apply(changed, 0, 'thermal_ui_'+name, value, service.validator, run_only=True)
            cfg = stage_config(changed.profile.stages[0])
            assert 'System-drive authorization cleared for this stage' in message
            assert not cfg.system_device_ids and not cfg.control_plane_colocation and not cfg.system_swap
            assert stage_config(changed.profile.stages[1]).system_device_ids == ['wwn:private-0']
            assert 'Included in 1/' in run_system_drive_summary(changed.profile)
        assert quick.read_bytes() == original


def run_thermal_automatic_budget_checks():
    # Deterministic low/high-resource, mixed-class, unknown and duplicate coverage.
    config=ThermalConfig(access_mode='shared_readonly_opt_in',aggregate_iops_limit=1,aggregate_bps_limit=1,temperature_limit_c=75)
    def plan(config, devices):
        return dict(targets=[dict(r,rate=pilot_rate(config,r['device_id'],r['drive_class']))for r in devices])
    assert automatic_limits(config,plan(config,rows()))==(207,207*65536)
    assert automatic_limits(config,dict(targets=[])) is None
    assert automatic_limits(config,dict(targets=[dict(plan(config,rows())['targets'][0],eligible=False)])) is None
    system=dict(plan(config,rows())['targets'][0],system_drive=True)
    assert automatic_limits(config,dict(targets=[system])) is None
    uncertain=dict(plan(config,rows())['targets'][0],system_drive=None)
    assert automatic_limits(config,dict(targets=[uncertain])) is None
    bad=plan(config,rows());bad['targets'][0]['rate']['effective_iops']=1000
    reject(lambda:automatic_limits(config,bad))
    reject(lambda:automatic_limits(config,plan(config,rows()+[rows()[0]])))
    huge=[dict(rows()[i%3],device_id=f'id:{i}')for i in range(100)]
    assert automatic_limits(config,plan(config,huge))[0]==sum(pilot_rate(config,r['device_id'],r['drive_class'])['effective_iops']for r in huge)
    reject(lambda:automatic_limits(config,dict(targets=[dict(rows()[0],drive_class='unknown',rate={})])))
    profile,stage=fixture();m=stage.modules.storage_thermal
    m.access_mode='shared_readonly_opt_in';m.budget_mode='automatic'
    profile.stages.append(deepcopy(stage)) # same intent, independently bound stages
    manager=Mock();manager.sudo_noninteractive_ready.return_value=True
    calls=[]
    def readiness(c):
        calls.append(c.to_dict());result=plan(c,rows())
        result.update(status='READY' if c.aggregate_iops_limit==3112 else 'BLOCKED',backend=dict(status='available'),
                      configuration=c.to_dict(),runnable_devices=[r['device_id']for r in rows()])
        return result
    with patch('Modules.lvs_storage_thermal_runtime.inspect',return_value=dict(status='DEFERRED')),patch('Modules.lvs_storage_thermal_runtime.preview',side_effect=readiness):
        plans=prepare(profile,manager,None)
        assert len(plans)==1 and [c['aggregate_iops_limit']for c in calls]==[1,3112]
        assert all(s.modules.storage_thermal._resolved_aggregate_limits == (3112, 3112*65536) for s in profile.stages)
        assert set(plans)=={key(stage)}
        with execution_scope(profile):assert execution_plan(stage)['status']=='READY'
        # Changed intent cannot inherit old aggregate authority.
        m.intensity_percent=25
        with execution_scope(profile):assert execution_plan(stage)['status']=='BLOCKED'
    with patch('Modules.lvs_storage_thermal_runtime.inspect',return_value=dict(status='DEFERRED')),patch('Modules.lvs_storage_thermal_runtime.preview',return_value=dict(targets=[],status='BLOCKED')):
        plans=prepare(profile,manager,None)
        assert all(p['status']=='BLOCKED' for p in plans.values()) and m.__dict__.get('_resolved_aggregate_limits') is None


def run_thermal_automatic_runner_planning_checks():
    # Real production planner, temperatures/capability/private regular-file fixtures only.
    from smoke_tests.storage_thermal_runner_checks import RunnerFixture
    with TemporaryDirectory() as directory:
        f=RunnerFixture(directory,3)
        for r,kind in zip(f.rows,('hdd','ssd','nvme')):r['drive_class']=kind
        config=ThermalConfig(access_mode='shared_readonly_opt_in',aggregate_iops_limit=1,aggregate_bps_limit=1,temperature_limit_c=75)
        probe=f.runner.plan(config,f.rows,f.backend)
        assert probe['status']!='READY'
        limits=automatic_limits(config,probe);assert limits==(207,13565952)
        from dataclasses import replace
        ready=f.runner.plan(replace(config,aggregate_iops_limit=limits[0],aggregate_bps_limit=limits[1]),f.rows,f.backend)
        assert ready['status']=='READY' and len(ready['commands'])==3
        assert sum(d['rate']['effective_iops']for d in ready['devices'])==207
        f.rows[0].update(system_drive=True, eligible=False, reasons=['system access blocked'])
        probe=f.runner.plan(config,f.rows,f.backend)
        limits=automatic_limits(config,probe)
        assert limits==(192,12582912)
        shared=f.runner.plan(replace(config,aggregate_iops_limit=limits[0],aggregate_bps_limit=limits[1]),f.rows,f.backend)
        assert shared['status']=='READY' and not shared['partial_coverage']
        assert f.rows[0]['device_id'] not in shared['selected_devices']
        f.rows[0].update(system_drive=None, reasons=['unknown topology'])
        shared=f.runner.plan(replace(config,aggregate_iops_limit=limits[0],aggregate_bps_limit=limits[1]),f.rows,f.backend)
        assert shared['status']=='READY' and shared['partial_coverage']
        assert f.rows[0]['device_id'] in shared['blocked_devices']
        system_id = f.rows[0]['device_id']
        grouped = replace(config, system_device_ids=[system_id], control_plane_colocation=True,
                          temperature_limit_c=None)
        reject(lambda: f.runner.plan(grouped, f.rows, f.backend))
        f.rows[0].update(system_drive=True, topology_complete=True, eligible=True, reasons=[], system_authorization=dict(
            contract='shared_system_readonly_v1', physical_id=system_id, device_ids=[system_id],
            colocated=True, swap=False, worker_uid=64000, worker_gid=64000,
            operator_uid=1000, topology_generation='f' * 64))
        probe = f.runner.plan(grouped, f.rows, f.backend)
        limits = automatic_limits(grouped, probe)
        assert limits == (199, 199 * 65536)  # HDD system 7, SSD data 64, NVMe data 128
        ready = f.runner.plan(replace(grouped, aggregate_iops_limit=limits[0], aggregate_bps_limit=limits[1]),
                              f.rows, f.backend)
        assert ready['runnable_devices'] == [r['device_id'] for r in f.rows]
        assert [r['temperature_policy'] for r in ready['targets']] == [
            dict(warning_c=50, stop_c=70), dict(warning_c=60, stop_c=90), dict(warning_c=70, stop_c=90),
        ]
        f.temp=None
        probe=f.runner.plan(config,f.rows,f.backend)
        assert automatic_limits(config,probe) is None # missing monitoring never supplies budgets
        f.temp=30
        f.runner.budget=lambda:dict(memory_budget=1,memory_available=2,fd_limit=4)
        probe=f.runner.plan(config,f.rows,f.backend)
        assert automatic_limits(config,probe) is None # resource constraints are not hidden


def run_thermal_moderate_budget_checks():
    from dataclasses import replace
    from Modules.lvs_storage_thermal import MODERATE_POLICY, POLICY
    from smoke_tests.storage_thermal_runner_checks import RunnerFixture

    with TemporaryDirectory() as directory:
        kinds = ['hdd'] * 24 + ['ssd'] * 24 + ['nvme'] * 8
        fixture = RunnerFixture(directory, len(kinds))
        for row, kind in zip(fixture.rows, kinds):
            row['drive_class'] = kind
        config = ThermalConfig(policy=MODERATE_POLICY, access_mode='shared_readonly_opt_in',
                               aggregate_iops_limit=1, aggregate_bps_limit=1)
        probe = fixture.plan(config)
        assert probe['status'] == 'BLOCKED' and not probe['commands']
        limits = automatic_limits(config, probe)
        assert limits == (41_920, 2620 * 1048576)
        wrong_policy = deepcopy(probe)
        wrong_policy['targets'][0]['rate']['policy'] = POLICY
        reject(lambda: automatic_limits(config, wrong_policy))
        ready_config = replace(config, aggregate_iops_limit=limits[0], aggregate_bps_limit=limits[1])
        ready = fixture.plan(ready_config)
        assert ready['status'] == 'READY' and len(ready['commands']) == 56
        expected = {'hdd': 40, 'ssd': 1024, 'nvme': 2048}
        assert all(row['rate']['effective_iops'] == expected[row['drive_class']] for row in ready['targets'])
        for field in ('aggregate_iops_limit', 'aggregate_bps_limit'):
            reduced = replace(ready_config, **{field: getattr(ready_config, field) - 1})
            denied = fixture.plan(reduced)
            assert denied['status'] == 'BLOCKED' and not denied['commands']
        with patch.object(fixture.runner, 'budget', return_value=dict(memory_budget=128 * 1024**2, fd_limit=1024)):
            denied = fixture.plan(ready_config)
            assert 'insufficient available memory' in ' '.join(denied['reasons']) and not denied['commands']
        with patch.object(fixture.runner, 'budget', return_value=dict(memory_budget=1024**3, fd_limit=128)):
            denied = fixture.plan(ready_config)
            assert 'insufficient file-descriptor budget' in ' '.join(denied['reasons']) and not denied['commands']
        missing = fixture.rows[-1]
        missing.update(eligible=False, reasons=['Fixture unqualified topology'])
        partial = fixture.plan(ready_config)
        assert partial['status'] == 'READY' and partial['partial_coverage']
        assert partial['blocked_devices'] == [missing['device_id']]
        assert len(partial['commands']) == 55
        assert all(row['rate']['effective_iops'] == expected[row['drive_class']]
                   for row in partial['targets'] if row['state'] == 'ready')


def run_thermal_guided_tui_checks():
    import asyncio
    try:
        from Modules.lvs_tui_app import LinuxValidationSuiteTui
    except ModuleNotFoundError as exc:
        if exc.name != 'textual':raise
        print('SKIP optional Textual pilot');return
    class App(LinuxValidationSuiteTui):
        def _refresh_live_system_pane(self):pass
        def _set_detail(self,text):
            self.detail=text;super()._set_detail(text)
        async def _replace_sidebar_labels(self,view,labels,**kwargs):
            self.labels=list(labels)
            await super()._replace_sidebar_labels(view,labels,**kwargs)
    async def check():
        with TemporaryDirectory() as directory:
            service = Service(Path(directory))
            source = Path(service.settings.profiles_dir) / 'Source.json'
            quick = Path(__file__).resolve().parents[1] / 'profiles/Quick Test.json'
            service.profile_loader.save_profile(source, service.profile_loader.load_profile(quick))
            before = source.read_bytes()
            targets = passive_inventory(Path(directory))
            app=App(service)
            with patch('Modules.lvs_storage_thermal_targets.ThermalTargets', return_value=targets), \
                 patch.object(targets, 'topology', return_value=(set(), {'nvme0n3'}, [])) as topology, \
                 patch.object(targets, 'shared_holders', side_effect=AssertionError('configuration attempted shared proof')):
                async with app.run_test(size=(110,40))as pilot:
                    await pilot.pause();await app.action_show_profiles();await app.action_setup_run()
                    await pilot.press('o', '3');await pilot.pause()
                    assert app.setup_picker_key == 'stage_toggle'
                    await pilot.press('enter');await pilot.pause()
                    assert not app.run_setup.profile.stages[0].enabled
                    assert app.query_one('#items').index == 0
                    await pilot.press('down', 'enter');await pilot.pause()
                    assert not app.run_setup.profile.stages[1].enabled
                    assert app.query_one('#items').index == 1
                    await pilot.press('escape');await pilot.pause()
                    assert app.setup_picker_key == 'stage_override' and app.query_one('#items').index == 2, (app.setup_picker_key, app.query_one('#items').index)
                    await pilot.press('1', 'enter');await pilot.pause()
                    assert app.pending_input_field == 'stage_duration'
                    await pilot.press('escape');await pilot.pause()
                    assert app.setup_picker_key == 'stage_duration' and app.query_one('#items').index == 0
                    await pilot.press('b', '5', 'enter');await pilot.pause()
                    assert app.view_mode == 'stage_configuration'
                    async def activate(key):
                        index=next(i+1 for i,f in enumerate(app.stage_configuration_fields)if f.key==key)
                        await app._activate_stage_configuration_item(index);await pilot.pause()
                    async def choose(value):
                        app.query_one('#items').index=app.profile_edit_picker_options.index(value)
                        await pilot.press('enter');await pilot.pause()
                    await activate('thermal_ui_open')
                    await activate('thermal_ui_enabled');await choose('true')
                    with patch.object(targets, 'topology', side_effect=OSError('private inventory detail')):
                        await activate('thermal_ui_targets');await choose('individual')
                    assert app.stage_configuration_section == 'thermal'
                    assert 'Unable to read the passive drive inventory' in app.detail
                    assert 'private inventory detail' not in app.detail
                    await activate('thermal_ui_targets');await choose('individual')
                    topology.assert_called_once()
                    assert 'Example nvme' in '\n'.join(app.labels) and 'wwn:private-2' in '\n'.join(app.labels)
                    await activate('thermal_ui_drive:wwn:system');await choose('system')
                    assert stage_config(app.run_setup.profile.stages[0]).system_device_ids == ['wwn:system']
                    await activate('thermal_ui_drive:wwn:private-2');await choose('true')
                    await activate('thermal_ui_drive:wwn:system');await choose('false')
                    assert not stage_config(app.run_setup.profile.stages[0]).system_device_ids
                    assert app.run_setup.profile.stages[0].modules.storage_thermal.device_ids==['wwn:private-2']
                    await app._leave_stage_configuration();await activate('thermal_ui_advanced')
                    await activate('thermal_ui_block_kib');await choose('128')
                    assert app.run_setup.profile.stages[0].modules.storage_thermal.block_size==131072
                    await activate('thermal_ui_perdrive')
                    assert len(app.stage_configuration_fields)==1
                    await activate('thermal_ui_percent:wwn:private-2')
                    app.query_one('#setup-input').value='25'
                    await pilot.press('enter');await pilot.pause()
                    assert app.run_setup.profile.stages[0].modules.storage_thermal.per_device_percent=={'wwn:private-2':25}
                    await app._leave_stage_configuration();await app._leave_stage_configuration()
                    assert 'run override' in '\n'.join(app.labels)
                    assert not any('JSON' in row or 'system_access' in row for row in app.labels)
                    await app._leave_stage_configuration();await app._leave_stage_configuration()
                    assert app.setup_picker_key == 'stage_configuration_select' and app.query_one('#items').index == 0
                    assert source.read_bytes()==before
                    for stage in app.run_setup.profile.stages[:2]:
                        stage.enabled = True
                        stage.modules.storage_thermal.enabled = True
                        stage.modules.storage_thermal.access_mode = 'shared_readonly_opt_in'
                        stage.modules.storage_thermal.budget_mode = 'automatic'
                        stage.modules.storage_thermal.selection = 'all_internal'
                    await app._open_stage_override_picker()
                    await pilot.press('6');await pilot.pause()
                    assert app.setup_picker_key == 'run_thermal_system_drive'
                    app.query_one('#items').index = 1
                    await pilot.press('enter');await pilot.pause()
                    assert app.setup_picker_key == 'stage_override'
                    for stage in app.run_setup.profile.stages[:2]:
                        config = stage_config(stage)
                        assert config.selection == 'all_internal' and config.system_device_ids == ['wwn:system']
                    await app._restore_setup_sidebar()
                    direct = next(a for a in app.setup_actions if a.action == 'system_drive_picker')
                    assert 'Included in 2/' in direct.detail
                    await pilot.press('i');await pilot.pause()
                    assert app.setup_picker_key == 'run_thermal_system_drive_setup'
                    assert app.query_one('#items').index == 1
                    await pilot.press('escape');await pilot.pause()
                    assert app.view_mode == 'setup'
                    await pilot.press('i');await pilot.pause()
                    app.query_one('#items').index = 0
                    await pilot.press('enter');await pilot.pause()
                    assert app.view_mode == 'setup'
                    assert 'Excluded' in next(a.detail for a in app.setup_actions if a.action == 'system_drive_picker')
                    await pilot.press('i');await pilot.pause()
                    app.query_one('#items').index = 1
                    await pilot.press('enter');await pilot.pause()
                    assert app.view_mode == 'setup'
                    assert all(stage_config(s).system_device_ids == ['wwn:system'] for s in app.run_setup.profile.stages[:2])
                    assert source.read_bytes() == before
    asyncio.run(check())

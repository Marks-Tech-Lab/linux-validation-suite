"""On-demand boundary controls. Root/service tests execute only in sealed VMs."""
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
import os
import json
import subprocess
import sys
from tempfile import TemporaryDirectory

from Modules.lvs_storage_thermal_transient import ROOT_STAGER,MODE,Hold
from Modules.lvs_storage_thermal_execution import prepare,execution_scope
from smoke_tests.storage_thermal_execution_checks import fixture


def run_thermal_fresh_preparation_checks():
    from Modules import lvs_storage_thermal_transient as t

    provenance = dict(source={'status': 'complete', 'digest': 'a' * 64},
                      git={'tracked_worktree_state': 'clean', 'scoped_commit_match': True, 'commit': 'b' * 40})
    tools = {'fio': {'path': '/usr/bin/fio', 'sha256': sha256(b'fixture tool').hexdigest()},
             'compiler': {'path': '/usr/bin/gcc', 'sha256': 'c' * 64}}

    def build(destination, fio, *, root, compiler, build_env):
        assert root == checkout and fio == Path(tools['fio']['path']) and compiler == tools['compiler']['path']
        assert build_env['PATH'] == '/usr/bin:/bin'
        destination.mkdir()
        binary = destination / 'runtime/build/fio'
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b'fixture tool')
        preparation = destination / 'preparation.json'
        preparation.write_text(json.dumps({'compiler': tools['compiler'], 'fio_path': tools['fio']['path']}))
        from scripts.storage_thermal_prepare import LAUNCHER
        (destination/'launch.py').write_text(LAUNCHER)
        observer = destination/'runtime/scripts/storage_thermal_acceptance.py'
        observer.parent.mkdir()
        observer.write_bytes((root/'scripts/storage_thermal_acceptance.py').read_bytes())
        manifest = destination / 'manifest.json'
        manifest.write_text(json.dumps(dict(source=provenance['source'], files={
            'runtime/build/fio': t.digest(binary), 'preparation.json': t.digest(preparation),
            'launch.py': sha256(LAUNCHER.encode()).hexdigest(),
            'runtime/scripts/storage_thermal_acceptance.py': t.digest(root/'scripts/storage_thermal_acceptance.py'),
        })))
        assert t.digest(binary) == tools['fio']['sha256']
        return {'manifest_sha256': t.digest(manifest)}

    def build_failure(destination, *args, **kwargs):
        destination.mkdir()
        (destination / 'partial').touch()
        raise subprocess.CalledProcessError(1, ['cc'], stderr=b'fixture compiler failure')

    with TemporaryDirectory() as directory:
        checkout = Path(directory)
        for name in t.THERMAL_SOURCE_REQUIRED:
            path = checkout / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        with patch.object(t, 'ROOT', checkout), patch('os.getuid', return_value=1000), \
             patch('Modules.lvs_source_provenance.collect_source_provenance', return_value=provenance), \
             patch.object(t, 'system_tools', return_value=tools) as platform, \
             patch('scripts.storage_thermal_prepare.prepare', side_effect=build) as compiler:
            authorized = t.session_inputs()
            platform.assert_not_called()
            assert not (checkout / 'build').exists()
            compiler.side_effect = build_failure
            try:
                t.prepare_candidate()
            except t.PreparationUnavailable as exc:
                assert 'fixture compiler failure' in str(exc)
            else:
                raise AssertionError('interrupted build accepted')
            assert not list((checkout / 'build/thermal-on-demand').iterdir())
            compiler.side_effect = build
            candidate = t.prepare_candidate()
            assert all(candidate[key] == value for key, value in authorized.items())
            compiler.reset_mock()
            assert t.prepare_candidate(previous=candidate) is candidate
            compiler.assert_not_called()
            (Path(candidate['bundle']) / 'runtime/build/fio').write_bytes(b'changed candidate')
            rebuilt = t.prepare_candidate(previous=candidate)
            assert rebuilt['bundle'] != candidate['bundle']
            compiler.assert_called_once()
            platform.return_value = dict(tools, fio=dict(tools['fio'], sha256='changed'))
            try:
                t.prepare_candidate(previous=rebuilt)
            except t.PreparationUnavailable as exc:
                assert 'restart LVS' in exc.operator_reason
            else:
                raise AssertionError('changed platform tool accepted within an existing session')

    with patch.object(t, 'tool', side_effect=FileNotFoundError('missing system tools')):
        try:
            t.system_tools()
        except t.PreparationUnavailable as exc:
            assert 'native C compiler is unavailable' in exc.operator_reason
        else:
            raise AssertionError('missing compiler accepted')


def run_thermal_bundled_fio_checks():
    from io import BytesIO
    import tarfile
    from Modules import lvs_storage_thermal_transient as t
    from Modules import lvs_storage_thermal_fio as bundled

    release = bundled.approved_source(t.ROOT)
    with TemporaryDirectory() as directory:
        checkout = Path(directory)
        bundled.unpack(release, checkout)
        assert (checkout / bundled.VERSION / 'COPYING').is_file()
        bad = BytesIO()
        with tarfile.open(fileobj=bad, mode='w:gz') as archive:
            entry = tarfile.TarInfo(bundled.VERSION + '/escape')
            entry.type = tarfile.SYMTYPE
            entry.linkname = '/outside'
            archive.addfile(entry)
        try:
            bundled.unpack(bad.getvalue(), checkout)
        except ValueError:
            pass
        else:
            raise AssertionError('archive symlink accepted')
        corrupted = checkout / bundled.ARCHIVE
        corrupted.parent.mkdir(parents=True)
        corrupted.write_bytes(b'altered release')
        with patch.object(t, 'ROOT', checkout), \
             patch.object(t, 'tool', side_effect=lambda name: '/usr/bin/' + name), \
             patch('Modules.lvs_storage_thermal_backend.executable_identity',
                   side_effect=lambda path: {'path': path, 'sha256': 'fixture'}), \
             patch('subprocess.run', return_value=SimpleNamespace(stdout='fio-3.41\n')):
            try:
                t.system_tools()
            except t.PreparationUnavailable as exc:
                assert 'source could not be verified' in exc.operator_reason
            else:
                raise AssertionError('altered source accepted')
    for version in ('fio-3.42', 'fio-3.41', 'fio-3.43', None):
        def identify(path):
            if version is None and path.endswith('/fio'):
                raise FileNotFoundError(path)
            return {'path': path, 'sha256': 'fixture'}
        with patch.object(t, 'tool', side_effect=lambda name: '/usr/bin/' + name), \
             patch('Modules.lvs_storage_thermal_backend.executable_identity', side_effect=identify), \
             patch('subprocess.run', return_value=SimpleNamespace(stdout=version)):
            tools = t.system_tools()
            assert ('make' in tools) == (version != 'fio-3.42')
            if 'make' in tools:
                assert tools['fio']['archive_sha256'] == bundled.ARCHIVE_SHA256
            else:
                assert tools['fio']['path'] == '/usr/bin/fio'


def run_thermal_legacy_startup_checks():
    from Modules import lvs_storage_thermal_transient as t

    def verify(files, loaded):
        with patch.object(t, 'systemctl', side_effect=[files, loaded]):
            t.verify_legacy_units()

    verify('', '')
    verify('lvs-thermal-1000.service masked enabled', 'lvs-thermal-1000.service masked inactive dead')
    verify('lvs-thermal-demand-1000.service transient -', 'lvs-thermal-demand-1000.service loaded active running')
    for files, loaded in (
        ('lvs-thermal-2000.service enabled enabled', ''),
        ('lvs-thermal-2000.service disabled disabled', ''),
        ('lvs-thermal-2000.service masked enabled', 'lvs-thermal-2000.service masked deactivating stop'),
        ('', 'lvs-thermal-2000.service loaded activating start'),
        ('', 'lvs-thermal-2000.service'),
    ):
        try:
            verify(files, loaded)
        except ValueError as exc:
            assert 'requires separately approved retirement' in str(exc)
        else:
            raise AssertionError('unresolved legacy owner accepted')


def run_thermal_transient_candidate_checks():
    from Modules.lvs_storage_thermal_runtime import inspect
    from Modules.lvs_storage_thermal import stage_config
    _,s=fixture()
    with patch('Modules.lvs_storage_thermal_runtime.owned_path',side_effect=FileNotFoundError),patch('Modules.lvs_storage_thermal_runtime.on_demand_candidate',return_value=True),patch('Modules.lvs_storage_thermal_runtime.rpc',side_effect=AssertionError('preview RPC')),patch('subprocess.run',side_effect=AssertionError('preview process')):
        result=inspect(stage_config(s));assert result['status']=='DEFERRED'and result['on_demand_startup']and not result['execution_ready']
    with patch('Modules.lvs_storage_thermal_runtime.owned_path',side_effect=FileNotFoundError),patch('Modules.lvs_storage_thermal_runtime.on_demand_candidate',return_value=False):
        try:inspect(stage_config(s))
        except ValueError:pass
        else:raise AssertionError('unsupported supervisor accepted')


def run_thermal_transient_approval_checks():
    p,s=fixture();manager=Mock();manager.sudo_noninteractive_ready.return_value=True
    passive=dict(status='DEFERRED',on_demand_startup=True)
    approved=dict(source={'digest':'a'*64},manifest_sha256='b'*64, stager_sha256='c'*64,
                  commit='d'*40, build={'fio_version':'fio-3.42'}, bundle='/tmp/fixture')
    lease=Mock()
    with patch('Modules.lvs_storage_thermal_runtime.inspect',return_value=passive),patch('Modules.lvs_storage_thermal_transient.prepare_candidate',return_value=approved),patch('Modules.lvs_storage_thermal_transient.start_and_hold',return_value=lease)as start,patch('Modules.lvs_storage_thermal_runtime.preview',return_value=dict(status='READY')):
        deny=Mock(return_value=False);plans=prepare(p,manager,deny)
        assert list(plans.values())[0]['status']=='BLOCKED';deny.assert_called_once();start.assert_not_called()
        manager.sudo_noninteractive_ready.assert_called_once()  # cached sudo is NOT source approval
        yes=Mock(return_value=True);plans=prepare(p,manager,yes)
        assert list(plans.values())[0]['execution_ready'];yes.assert_called_once();start.assert_called_once_with(approved)
        with execution_scope(p):pass
        lease.close.assert_called()
        lease.reset_mock()
        with patch('Modules.lvs_storage_thermal_runtime.preview',return_value=dict(status='BLOCKED')):
            prepare(p,manager,yes)
        lease.close.assert_called_once()
        yes.assert_called_once()  # exact approval reused without prompting
        changed = dict(approved, manifest_sha256='e'*64)
        with patch('Modules.lvs_storage_thermal_transient.prepare_candidate',return_value=changed):
            prepare(p,manager,deny)
        assert deny.call_count == 2 and start.call_count == 2
    from tempfile import TemporaryDirectory
    import json
    from Modules.lvs_storage_thermal_transient import _candidate_unchanged, digest
    with TemporaryDirectory() as directory:
        root = Path(directory)
        tool = root / 'fixture-tool'
        compiler = root / 'fixture-compiler'
        tool.write_bytes(b'approved tool')
        compiler.write_bytes(b'approved compiler')
        manifest = root / 'manifest.json'
        manifest.write_text(json.dumps({'files': {tool.name: digest(tool)}}))
        provenance = {name: approved[name] for name in ('source', 'commit', 'stager_sha256')}
        tools = {'compiler': {'path': str(compiler), 'sha256': digest(compiler)}}
        candidate = dict(provenance, bundle=directory, manifest_sha256=digest(manifest), system_tools=tools)
        assert _candidate_unchanged(candidate, provenance, tools)
        assert not _candidate_unchanged(candidate, dict(provenance, source={'digest': 'changed'}), tools)
        tool.write_bytes(b'changed tool')
        assert not _candidate_unchanged(candidate, provenance, tools)
        tool.write_bytes(b'approved tool')
        assert not _candidate_unchanged(candidate, provenance, {'compiler': {'sha256': 'changed'}})
    from Modules.lvs_storage_thermal_system import SystemAuthority
    try:SystemAuthority('/unused',dict(runtime_mode=MODE)).worker()
    except ValueError as e:assert 'non-root worker identity' in str(e)
    else:raise AssertionError('temporary system access authorized')


def run_thermal_transient_stager_checks():
    from scripts.storage_thermal_transient_probe import client
    with patch('pathlib.Path.read_text',side_effect=FileNotFoundError('no VM seal')),patch('Modules.lvs_storage_thermal_runtime.preview',side_effect=AssertionError('host workload path')):
        try:client('not-a-host-target')
        except FileNotFoundError:pass
        else:raise AssertionError('unsealed client accepted')
    from Modules.lvs_storage_thermal_transient import start
    with patch('Modules.lvs_storage_thermal_transient.tool',side_effect=lambda name:'/trusted/'+name),patch('subprocess.run',return_value=SimpleNamespace(returncode=0,stdout='{}',stderr=''))as run:
        start(dict(bundle='/approved/snapshot',manifest_sha256='a'*64,source={'digest':'b'*64},executable='/untrusted/ignored'))
        argv=run.call_args.args[0]
        assert argv[:6]==['/trusted/sudo','-n','/trusted/python3','-I','-B','-c']
        assert argv[6]==ROOT_STAGER and '/untrusted/ignored'not in argv
        assert argv[-1] == 'b'*64
    # A normal process can never turn the stager into an unprivileged fallback.
    # Even when CI runs as root, this child is deliberately non-root.
    kw=dict(user=65534,group=65534,extra_groups=())if os.geteuid()==0 else{}
    r=subprocess.run(['/usr/bin/python3','-I','-B','-c',ROOT_STAGER,'/nonexistent','0'*64,'1000','1'*64],capture_output=True,text=True,timeout=5,**kw)
    assert r.returncode and 'explicit sudo bootstrap required'in r.stderr
    # Actual protected-copy, symlink/type, version and startup tests are VM-only.
    compile(ROOT_STAGER,'fixed-root-stager','exec')


def run_thermal_gitless_source_checks():
    from shutil import copyfile
    from Modules import lvs_storage_thermal_transient as t
    from Modules.lvs_privileged import PrivilegedTelemetryManager
    from Modules.lvs_source_provenance import _source_snapshot

    with TemporaryDirectory() as directory:
        checkout = Path(directory)
        _, scoped = _source_snapshot(t.ROOT)
        for name in set(scoped) | set(t.THERMAL_SOURCE_REQUIRED):
            target = checkout / name
            target.parent.mkdir(parents=True, exist_ok=True)
            copyfile(t.ROOT / name, target)
        assert not (checkout / '.git').exists()
        with patch.object(t, 'ROOT', checkout), patch('os.getuid', return_value=1000):
            initial = t.session_inputs()
            assert initial['git_association'] == 'absent' and initial['commit'] == ''
            manager = PrivilegedTelemetryManager(SimpleNamespace())
            with patch.object(manager, 'enable_enhanced_telemetry', return_value=True), \
                 patch.object(manager, 'sudo_noninteractive_ready', return_value=True):
                assert manager.authorize_supported_features()  # telemetry alone
                assert manager.thermal_session_inputs is None
                prompt = manager.review_thermal_source()
                assert initial['source']['digest'] in prompt and 'independently trust' in prompt
                assert manager.authorize_supported_features()
                assert manager.thermal_session_inputs == initial
                manager.review_thermal_source()
                helper = checkout / 'scripts/storage_thermal_acceptance.py'
                original = helper.read_bytes()
                helper.write_bytes(original + b'\n# changed preparation input\n')
                assert t.session_inputs()['source'] == initial['source']
                assert manager.authorize_supported_features() and manager.thermal_session_inputs is None
                helper.write_bytes(original)
                manager.review_thermal_source()
                path = checkout / 'Modules/lvs_storage_thermal_stage.py'
                path.write_bytes(path.read_bytes() + b'\n# edited after approval\n')
                assert manager.authorize_supported_features()
                assert manager.thermal_session_inputs is None and 'changed' in manager.thermal_session_unavailable
                assert t.session_inputs()['source']['digest'] != initial['source']['digest']
                path.unlink()
                assert 'incomplete' in manager.review_thermal_source()
                assert manager.authorize_supported_features() and manager.thermal_session_inputs is None
        assert not (checkout / '.git').exists() and not (checkout / 'build').exists()


def run_thermal_transient_lifetime_checks():
    hold=Hold.__new__(Hold);connection=Mock();hold.connection=connection
    hold.close();hold.close();connection.close.assert_called_once()
    from Modules.lvs_run_executor import RunExecutor,RunExecutionError
    from Modules.lvs_run_launch import RunLaunchCoordinator,RunLaunchRequest
    from Modules.lvs_run_metadata import RunMetadata
    for capture in (False,True):
        p,s=fixture();lease=Mock();p._thermal_execution_preparation=dict(stages=[],plans={},lease=lease)
        orchestrator = Mock()
        orchestrator.dry_run.return_value = {'runnable': True}
        executor=RunExecutor(settings=SimpleNamespace(),profile_loader=None,orchestrator=orchestrator,default_run_metadata=lambda _:RunMetadata(),ensure_enhanced_telemetry_ready=lambda:False,run_heatsoak_if_requested=lambda *a,**k:False)
        request=RunLaunchRequest(Path('fixture'),setup=SimpleNamespace(profile=p,labels=['CPU']))
        try:
            if capture:RunLaunchCoordinator(executor).run_prepared_capture(request)
            else:assert RunLaunchCoordinator(executor).run_prepared_direct(request)is None
        except RunExecutionError:assert capture
        lease.close.assert_called_once();executor.orchestrator.run.assert_not_called()
    p,s=fixture();lease=Mock();p._thermal_execution_preparation=dict(lease=lease)
    with patch('Modules.lvs_run_executor.build_profile_run_context',side_effect=ValueError('invalid metadata')):
        try:executor._profile_run_context(Path('fixture'),None,SimpleNamespace(profile=p))
        except ValueError:pass
        else:raise AssertionError('bad metadata accepted')
    lease.close.assert_called_once();assert not hasattr(p,'_thermal_execution_preparation')

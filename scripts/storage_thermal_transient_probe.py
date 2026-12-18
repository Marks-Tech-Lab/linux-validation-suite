"""Sealed VM only. Actual root stager, transient systemd and guarded data I/O."""
from pathlib import Path
import hashlib
import json
import os
import subprocess
import sys
import time
import re
from types import SimpleNamespace


def client_seal():
    token=json.loads(Path('/fixture.json').read_text())['token']
    if (not re.fullmatch('[0-9a-f]{12}',token) or
            'lvs_fixture='+token not in Path('/proc/cmdline').read_text().split() or
            'QEMU'not in Path('/sys/class/dmi/id/sys_vendor').read_text()or os.getuid()!=1000):
        raise RuntimeError('outside sealed disposable VM client')


def _integrated_client_stage(config, directory, *, temperature_stop=False, cancel_after=None, death_control=False):
    from contextlib import ExitStack
    from Modules.lvs_run_launch import RunLaunchCoordinator, RunLaunchRequest
    from Modules.lvs_run_metadata import RunMetadata
    from Modules.lvs_storage_thermal_execution import execution_scope
    from scripts.storage_thermal_integrated_probe import primary

    def prepare(profile):
        setup = SimpleNamespace(profile=profile, profile_path=Path('/lvs/fixture.json'),
                                metadata=RunMetadata(), heatsoak_minutes=0)
        coordinator = RunLaunchCoordinator(SimpleNamespace())
        request = RunLaunchRequest.from_setup(setup)
        plans = coordinator.prepare_execution(request,
            privilege_manager=SimpleNamespace(sudo_noninteractive_ready=lambda: True, start_keepalive=lambda: None),
            authorize=lambda: False)
        assert coordinator.review_execution(request, plans, review=lambda _: True)
        scopes.enter_context(execution_scope(profile))

    directory.mkdir()
    with ExitStack() as scopes:
        return primary(None, config.to_dict(), directory, config.duration_seconds,
                       prepare_execution=prepare, temperature_stop=temperature_stop,
                       cancel_after=cancel_after, death_control=death_control)


def selected_root_client(identity, candidate):
    client_seal()
    from dataclasses import replace
    from Modules.lvs_storage_thermal import ThermalConfig
    from Modules.lvs_storage_thermal_runtime import preview, rpc
    from Modules.lvs_storage_thermal_system import postexec_witness_valid

    approved = json.loads(Path(candidate).read_text())
    health = rpc('health')
    fio = Path(health['root'])/'runtime/build/fio'
    assert os.access(fio, os.X_OK)
    try:
        fio.read_bytes()
    except PermissionError:
        pass
    else:
        raise AssertionError('Unprivileged operator could read protected fio')
    base = ThermalConfig(access_mode='shared_readonly_opt_in', selection='individual',
                         device_ids=[identity], rate_mode='advanced', duration_seconds=35,
                         iops=8, bandwidth_bytes_per_second=524288, aggregate_iops_limit=8,
                         aggregate_bps_limit=524288, monitoring='required', temperature_limit_c=60)
    denied = preview(base, expected_runtime=approved)
    assert denied['status'] == 'BLOCKED' and not denied['runnable_devices'], denied
    config = replace(base, system_device_ids=[identity], control_plane_colocation=True)
    swap_case = Path('/shared-campaign').read_text() == 'ext4-transient-swap'
    if swap_case:
        excluded = preview(config, expected_runtime=approved)
        assert excluded['status'] == 'BLOCKED' and not excluded['runnable_devices'], excluded
        config = replace(config, system_swap=True)
    plan = preview(config, expected_runtime=approved,
                   generation=denied['installed_runtime']['generation'])
    assert plan['status'] == 'READY' and plan['runnable_devices'] == [identity], plan
    target, = [row for row in plan['targets'] if row['device_id'] == identity]
    if swap_case:
        assert target['system_authorization']['swap'] is True
        source, = target['system_authorization']['swap_sources']
        assert source['path'] == '/fixture.swap' and source['kind'] == 'file' and source['private']
    directory = Path('/var/tmp/lvs-root-operator/integrated')
    result = _integrated_client_stage(config, directory)
    auxiliary = result['auxiliary']
    assert result['primary_verdict'] == 'pass' and auxiliary['cleanup_confirmed'], result
    assert auxiliary['admission_revocation_confirmed'] and not auxiliary['primary_validation_gating'], auxiliary
    assert auxiliary['executed_devices'] == [identity], auxiliary
    device, = auxiliary['devices']
    assert device['read_ios'] > 0 and device['read_bytes'] == 65536 * device['read_ios'], device
    performance = device['fio_read_performance']
    assert performance['completion_latency_ns']['samples'] == device['read_ios'], performance
    assert performance['fio_depth_percent']['1'] == 100, performance
    assert device['temperature_status'] == 'monitored' and all(device[key] == 0 for key in
        ('write_ios', 'discard_ios', 'flush_ios', 'errors', 'outstanding_descriptors')), device
    worker, = auxiliary['stage_launch_ownership']['workers']
    assert worker['io_admission'] == 'committed' and worker['reaped'] is True, worker
    authority = target['system_authorization']
    assert postexec_witness_valid(device['guard_evidence']['postexec_confidentiality'],
        authority['worker_uid'], authority['worker_gid'], device['pid'], target['identity']), device
    from shutil import copytree
    copytree(directory, '/control/user/integrated')
    cancelled = _integrated_client_stage(config, directory.parent/'cancelled', cancel_after=2)
    stopped = cancelled['auxiliary']
    assert cancelled['aborted'] and stopped['auxiliary_outcome'] == 'STOPPED', cancelled
    assert (stopped['devices'][0]['read_ios'] > 0 and stopped['cleanup_confirmed']
            and stopped['admission_revocation_confirmed']), stopped
    copytree(directory.parent/'cancelled', '/control/user/cancelled')
    (Path('/control/user')/'selected-root.json').write_text(json.dumps(
        dict(plan=plan, denied=denied, result=result, cancelled=cancelled), indent=2))


def selected_root_death_client(identity, candidate):
    client_seal()
    from Modules.lvs_storage_thermal import ThermalConfig
    from Modules.lvs_storage_thermal_runtime import preview
    approved = json.loads(Path(candidate).read_text())
    config = ThermalConfig(access_mode='shared_readonly_opt_in', selection='individual',
        device_ids=[identity], system_device_ids=[identity], control_plane_colocation=True,
        duration_seconds=35, rate_mode='advanced', iops=8, aggregate_iops_limit=8,
        aggregate_bps_limit=524288, temperature_limit_c=60)
    assert preview(config, expected_runtime=approved)['status'] == 'READY'
    terminal = _integrated_client_stage(config, Path('/var/tmp/lvs-root-operator/owner-loss'), death_control=True)
    Path('/control/user/owner-loss.json').write_text(json.dumps(terminal, indent=2))
    assert terminal['primary_verdict'] == 'pass', terminal
    assert terminal['auxiliary']['auxiliary_outcome'] == 'ERROR' and not terminal['auxiliary']['cleanup_confirmed'], terminal


def _run_selected_fixture(hook, command):
    from __main__ import seal
    from shutil import copytree
    from Modules.lvs_storage_thermal_recovery import blocker, read_state
    from Modules.lvs_storage_thermal_runtime import TRANSIENT_TOOLS
    from Modules.lvs_storage_thermal_transient import ENV, ROOT_STAGER, digest, systemctl

    seal()
    passwd = Path('/etc/passwd')
    group = Path('/etc/group')
    passwd.write_text('root:x:0:0:root:/root:/bin/sh\noperator:x:1000:1000:operator:/control/user:/bin/sh\n')
    group.write_text('root:x:0:\noperator:x:1000:\n')
    static = {p: p.read_bytes() for p in (passwd, group)}
    user = Path('/control/user')
    user.mkdir()
    os.chown(user, 1000, 1000)
    result_dir = Path('/var/tmp/lvs-root-operator')
    result_dir.mkdir(parents=True)
    os.chown(result_dir, 1000, 1000)
    assert result_dir.stat().st_dev == Path('/').stat().st_dev
    bundle = Path('/control/user-source')
    copytree('/opt/lvs-thermal-fixture', bundle)
    launcher = bundle/'launch.py'
    needle = 'if integrated_serve or integrated_client:\n'
    source = launcher.read_text()
    assert source.count(needle) == 1
    launcher.write_text(source.replace(needle, hook + needle))
    manifest_path = bundle/'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    manifest['files']['launch.py'] = digest(launcher)
    manifest_path.write_text(json.dumps(manifest))
    for item in (bundle, *bundle.rglob('*')):
        os.chown(item, 1000, 1000)
    candidate = Path('/control/candidate.json')
    candidate.write_text(json.dumps(dict(source=manifest['source'],
        tools={name: manifest['files'][name] for name in TRANSIENT_TOOLS})))
    def invoke():
        return subprocess.run(['/usr/bin/python3', '-I', '-B', '-c', ROOT_STAGER,
            str(bundle), digest(manifest_path), '1000', manifest['source']['digest']], env=dict(ENV, SUDO_UID='1000'),
            capture_output=True, text=True, timeout=90, umask=0o077)

    staged = invoke()
    assert staged.returncode == 0, staged.stderr
    startup = json.loads(staged.stdout)
    root = Path(startup['root'])
    installed = json.loads((root/'manifest.json').read_text())
    assert installed['worker_uid'] != 1000 and installed['identity_invocation'], installed
    assert (root/'runtime/build/fio').stat().st_mode & 0o777 == 0o711
    socket = Path('/run/lvs-thermal/1000.sock')
    end = time.monotonic() + 20
    while not socket.exists() and time.monotonic() < end:
        time.sleep(.1)
    assert socket.exists(), systemctl('status', installed['unit'], check=False)
    # Reach the socket as a different UID with the operator's group. Kernel
    # filesystem access must not grant the authenticated service operations.
    different_peer = subprocess.run(['/usr/bin/python3', '-B', '-c',
        "from pathlib import Path; from Modules import lvs_storage_thermal_runtime as r; "
        "r.endpoint=lambda:Path('/run/lvs-thermal/1000.sock'); r.rpc('health')"],
        user=1001, group=1000, extra_groups=(), capture_output=True, text=True,
        env=dict(PATH='/usr/bin:/bin', PYTHONPATH='/lvs'), timeout=20)
    assert different_peer.returncode, 'Foreign UID obtained authenticated runtime health'
    assert ('EOFError' in different_peer.stderr or 'ConnectionResetError' in different_peer.stderr
            or 'BrokenPipeError' in different_peer.stderr or 'credential' in different_peer.stderr.lower()), different_peer.stderr
    client = ['/usr/bin/python3', '-B', '/lvs/scripts/storage_thermal_transient_probe.py', *command, str(candidate)]
    options = dict(user=1000, group=1000, extra_groups=(), env=dict(PATH='/usr/bin:/bin', PYTHONPATH='/lvs'))
    paging = {}
    if Path('/shared-campaign').read_text() == 'ext4-transient-swap':
        import mmap
        from Modules.lvs_storage_thermal_targets import ThermalTargets
        def swapout():
            return int(dict(line.split() for line in Path('/proc/vmstat').read_text().splitlines())['pswpout'])
        def swap_used():
            return int(next(line.split()[3] for line in Path('/proc/swaps').read_text().splitlines()
                            if line.startswith('/fixture.swap')))
        def active_owner(directory):
            try:
                workers = json.loads((directory/'launch_ownership.json').read_text())['workers']
            except (OSError, ValueError, KeyError):
                return False
            return any(worker.get('io_admission') == 'committed' and not worker.get('reaped') for worker in workers)
        targets = ThermalTargets()
        before = targets.topology()
        assert not before[2]
        generation = targets.topology_generation
        with Path('/control/client.stdout').open('w') as out, Path('/control/client.stderr').open('w') as err, \
             subprocess.Popen(client, stdout=out, stderr=err, **options) as process:
            try:
                deadline = time.monotonic() + 80
                active = False
                while process.poll() is None and time.monotonic() < deadline:
                    for live in Path('/var/lib/lvs-thermal/integrated/1000').glob('*/live.json'):
                        try:
                            observation = json.loads(live.read_text())
                        except (OSError, ValueError):
                            continue
                        active = active_owner(live.parent) and any(
                            (entry.get('observation') or {}).get('device_read_ios_since_launch', 0) > 0
                            for entry in observation.get('devices', ()))
                        if active:
                            break
                    if active:
                        break
                    time.sleep(.1)
                assert active, 'no admitted drive activity before paging'
                before_pages = swapout()
                used_before = swap_used()
                with mmap.mmap(-1, 16*1024**2, flags=mmap.MAP_PRIVATE|mmap.MAP_ANONYMOUS) as memory:
                    memory.write(b'P'*(16*1024**2))
                    memory.madvise(21)  # MADV_PAGEOUT, guest fixture only
                    time.sleep(1)
                    paging['swapout_pages'] = swapout() - before_pages
                    assert paging['swapout_pages'] > 0 and memory[0] == ord('P')
                    paging['swap_used_before_kib'] = used_before
                    paging['swap_used_during_kib'] = swap_used()
                    assert paging['swap_used_during_kib'] > used_before and active_owner(live.parent)
                    current = targets.topology()
                    assert not current[2] and targets.topology_generation == generation
                    paging['swap_configuration_unchanged'] = True
                paging['paging_during_admission'] = True
                assert process.wait(timeout=100) == 0, Path('/control/client.stderr').read_text()
            finally:
                if process.poll() is None:
                    process.kill()
    else:
        done = subprocess.run(client, capture_output=True, text=True, timeout=180, **options)
        Path('/control/client.stdout').write_text(done.stdout)
        Path('/control/client.stderr').write_text(done.stderr)
        assert done.returncode == 0, done.stderr
    end = time.monotonic() + 55
    while root.exists() and time.monotonic() < end:
        time.sleep(.2)
    assert not root.exists() and not socket.exists()
    assert systemctl('is-active', installed['identity_unit'], check=False) != 'active'
    assert systemctl('is-active', installed['unit'], check=False) != 'active'
    recovery = Path('/var/lib/lvs-thermal/storage_thermal_recovery_required.json')
    state = read_state(recovery)
    assert state['state'] == 'CLEAN' and state['cleanup_confirmed'] and not blocker(recovery), state
    assert all(p.read_bytes() == data for p, data in static.items())
    Path('/control/recovery-final.json').write_text(json.dumps(state, indent=2))
    Path('/control/mountinfo.txt').write_text(Path('/proc/self/mountinfo').read_text())
    proof = dict(source=manifest['source'], startup=startup, worker_uid=installed['worker_uid'],
                invocation=installed['identity_invocation'], canonical_CLEAN=True, idle_cleanup=True,
                identity_released=True, static_accounts_unchanged=True,
                 foreign_peer_rejected=True, synthetic_temperature=True, synthetic_primary=True)
    proof.update(paging)
    if command[0] == '--selected-root' and Path('/shared-campaign').read_text() == 'ext4-transient-root':
        restarted = invoke()
        assert restarted.returncode == 0, restarted.stderr
        startup = json.loads(restarted.stdout)
        root = Path(startup['root'])
        installed = json.loads((root/'manifest.json').read_text())
        end = time.monotonic() + 20
        while not socket.exists() and time.monotonic() < end:
            time.sleep(.1)
        assert socket.exists()
        client = ['/usr/bin/python3', '-B', '/lvs/scripts/storage_thermal_transient_probe.py',
                  '--selected-root-death', command[1], str(candidate)]
        with Path('/control/owner-loss.log').open('w') as log, subprocess.Popen(
                client, user=1000, group=1000, extra_groups=(), stdout=log, stderr=log,
                env=dict(PATH='/usr/bin:/bin', PYTHONPATH='/lvs')) as process:
            end = time.monotonic() + 60
            admitted = user/'kill-ready'
            while not admitted.exists() and process.poll() is None and time.monotonic() < end:
                time.sleep(.1)
            assert admitted.exists() and process.poll() is None, Path('/control/owner-loss.log').read_text()
            systemctl('kill', installed['unit'], '--kill-whom=main', '--signal=SIGKILL')
            assert process.wait(timeout=90) == 0, Path('/control/owner-loss.log').read_text()
        armed = read_state(recovery)
        assert armed['state'] == 'ARMED' and blocker(recovery) and root.exists(), armed
        assert systemctl('is-active', installed['identity_unit'], check=False) == 'active'
        refused = invoke()
        assert refused.returncode and read_state(recovery) == armed
        Path('/control/recovery-after-owner-loss.json').write_text(json.dumps(armed, indent=2))
        proof.update(owner_loss_ARMED=True, owner_loss_restart_blocked=True, owner_loss_identity_retained=True)
    return proof


def selected_root(path):
    from __main__ import seal
    from Modules.lvs_storage_thermal_targets import ThermalTargets

    token = seal()
    swap_case = Path('/shared-campaign').read_text() == 'ext4-transient-swap'
    if swap_case:
        # Sealed disposable ext4 root only. Production never changes swap.
        with open('/fixture.swap', 'xb') as swap:
            os.fchmod(swap.fileno(), 0o600)
            os.posix_fallocate(swap.fileno(), 0, 32*1024**2)
        subprocess.run(['/bin/mkswap', '/fixture.swap'], check=True, capture_output=True)
        subprocess.run(['/bin/swapon', '/fixture.swap'], check=True, capture_output=True)
    rows = ThermalTargets().discover(access_mode='shared_readonly_opt_in')
    row, = [row for row in rows if row['identity']['path'] == path and row['system_drive'] is True]
    identity = row['device_id']
    assert not row['eligible'] and row['topology_complete'], row
    # The selected disks and temperature source are fixtures. System-drive
    # authorization, service credentials, admission and cleanup are production.
    hook = f'''
if integrated_serve or integrated_client:
 from Modules.lvs_storage_thermal_service import RuntimePolicy
 if ('lvs_fixture=' + {token!r} not in pathlib.Path('/proc/cmdline').read_text().split()
         or 'QEMU' not in pathlib.Path('/sys/class/dmi/id/sys_vendor').read_text()
         or os.geteuid() != 0):
  raise SystemExit('Synthetic sensors are for the sealed guest only')
 original_runner = RuntimePolicy.runner
 def fixture_runner(self):
  runner = original_runner(self)
  runner.temperature = lambda row: dict(value_c=30., complete=True, synthetic_VM_sensor=True)
  return runner
 RuntimePolicy.runner = fixture_runner
'''
    evidence = _run_selected_fixture(hook, ['--selected-root', identity])
    return dict(evidence, contract=('lvs.storage_thermal.transient_swap_vm.v1' if swap_case
                                    else 'lvs.storage_thermal.transient_root_vm.v1'), identity=identity,
                guarded_execution=True, authorization_negative=True, authenticated_readiness=True)


def selected_data_pair(hdd_path, nvme_path):
    from __main__ import seal
    from Modules.lvs_storage_thermal_targets import ThermalTargets

    token = seal()
    rows = ThermalTargets().discover(access_mode='shared_readonly_opt_in')
    identities = []
    for path, kind in ((hdd_path, 'hdd'), (nvme_path, 'nvme')):
        row, = [row for row in rows if row['identity']['path'] == path]
        assert row['eligible'] and row['system_drive'] is False and row['drive_class'] == kind, row
        identities.append(row['device_id'])
    hdd, nvme = identities
    hook = f'''
if integrated_serve or integrated_client:
 from Modules.lvs_storage_thermal_service import RuntimePolicy
 if ('lvs_fixture=' + {token!r} not in pathlib.Path('/proc/cmdline').read_text().split()
         or 'QEMU' not in pathlib.Path('/sys/class/dmi/id/sys_vendor').read_text()
         or os.geteuid() != 0):
  raise SystemExit('Synthetic sensors are for the sealed guest only')
 original_runner = RuntimePolicy.runner
 def fixture_runner(self):
  runner = original_runner(self)
  def fixture_temperature(row):
   hot = row['device_id'] == {nvme!r} and pathlib.Path('/control/user/sensor-hot').exists()
   return dict(value_c=51. if hot else 30., complete=True, synthetic_VM_sensor=True)
  runner.temperature = fixture_temperature
  return runner
 RuntimePolicy.runner = fixture_runner
'''
    evidence = _run_selected_fixture(hook, ['--selected-data-pair', hdd, nvme])
    return dict(evidence, contract='lvs.storage_thermal.transient_data_pair_vm.v1', identities=identities,
                guarded_execution=True, aggregate_veto=True, independent_stop=True)


def selected_data_client(hdd, nvme, candidate):
    client_seal()
    from dataclasses import replace
    from Modules.lvs_storage_thermal import ThermalConfig
    from Modules.lvs_storage_thermal_runtime import preview

    approved = json.loads(Path(candidate).read_text())
    config = ThermalConfig(access_mode='shared_readonly_opt_in', selection='individual',
        device_ids=[hdd, nvme], duration_seconds=45, intensity_percent=50, per_device_percent={nvme: 3},
        aggregate_iops_limit=22, aggregate_bps_limit=1441792, temperature_warning_c=45,
        temperature_limit_c=50, monitoring='required')
    # Exercise both aggregate guards against the exact same independently
    # resolved protected-runtime devices.
    negative = {}
    for name, limited in (('iops', replace(config, aggregate_iops_limit=21)),
                          ('bandwidth', replace(config, aggregate_bps_limit=1441791))):
        response = preview(limited, expected_runtime=approved)
        assert response['status'] == 'BLOCKED' and not response['runnable_devices'], response
        assert set(response['blocked_devices']) == {hdd, nvme}
        assert all(any(f'aggregate {name}' in reason.lower() for reason in row['reasons'])
                   for row in response['targets']), response
        negative[name] = response
    plan = preview(config, expected_runtime=approved)
    assert plan['status'] == 'READY' and set(plan['runnable_devices']) == {hdd, nvme}, plan
    assert {r['device_id']: r['rate']['effective_iops'] for r in plan['targets']} == {hdd: 15, nvme: 7}, plan
    out = Path('/control/user')
    normal = _integrated_client_stage(config, out/'both')
    assert set(normal['auxiliary']['executed_devices']) == {hdd, nvme}, normal
    fault = _integrated_client_stage(config, out/'independent-stop', temperature_stop=True)
    packet = dict(plan=plan, negative=negative, normal=normal, independent_stop=fault)
    (out/'data-pair.json').write_text(json.dumps(packet, indent=2))
    for result in (normal, fault):
        assert result['primary_verdict'] == 'pass'
        storage = result['auxiliary']
        assert storage['cleanup_confirmed'] and storage['admission_revocation_confirmed'], storage
        assert not storage['primary_validation_gating'], storage
        assert all(d['read_ios'] > 0 and all(d[k] == 0 for k in (
            'write_ios', 'discard_ios', 'flush_ios', 'errors', 'outstanding_descriptors'))
            for d in storage['devices']), storage
    normal_workers = normal['auxiliary']['devices']
    assert min(r['ended_monotonic'] for r in normal_workers) - max(r['started_monotonic'] for r in normal_workers) > 5
    fault_workers = {row['device_id']: row for row in fault['auxiliary']['devices']}
    assert fault_workers[nvme]['safety_stop'] and not fault_workers[hdd]['safety_stop'], fault_workers
    assert fault_workers[nvme]['ended_monotonic'] + 5 < fault_workers[hdd]['ended_monotonic'], fault_workers


def client(identity, death=False, concurrent=False):
    client_seal()
    from Modules.lvs_storage_thermal import ThermalConfig
    from Modules.lvs_storage_thermal_execution import execution_scope
    from Modules.lvs_run_launch import RunLaunchCoordinator,RunLaunchRequest
    from Modules.lvs_run_metadata import RunMetadata
    from scripts.storage_thermal_integrated_probe import primary
    c=ThermalConfig(access_mode='shared_readonly_opt_in',selection='individual',device_ids=[identity],rate_mode='advanced',iops=8,bandwidth_bytes_per_second=524288,aggregate_iops_limit=16,aggregate_bps_limit=1048576,temperature_limit_c=60)
    results={}
    cases=[('death',35,None)]if death else[('normal',35,None)]if concurrent else[('normal',35,None),('cancel',45,2)]
    for case,seconds,cancel in cases:
        contexts=[]
        def preparation(profile):
            setup=SimpleNamespace(profile=profile,profile_path=Path('/lvs/fixture.json'),metadata=RunMetadata(),heatsoak_minutes=0)
            RunLaunchCoordinator(SimpleNamespace()).prepare_execution(RunLaunchRequest.from_setup(setup),privilege_manager=SimpleNamespace(sudo_noninteractive_ready=lambda:True,start_keepalive=lambda:None),authorize=lambda:False)
            scope=execution_scope(profile);scope.__enter__();contexts.append(scope)
        dest=Path('/control/user')/case;dest.mkdir()
        try:r=primary(None,dict(c.to_dict(),duration_seconds=seconds),dest,seconds,cancel_after=cancel,death_control=(death or concurrent),prepare_execution=preparation)
        finally:
            for scope in reversed(contexts):scope.__exit__(None,None,None)
        results[case]=r
        if death:
            assert r['primary_verdict']=='pass' and r['auxiliary']['auxiliary_outcome']=='ERROR' and not r['auxiliary']['cleanup_confirmed'],r
            continue
        assert r['auxiliary']['cleanup_confirmed'] and r['auxiliary']['executed_devices']==[identity],r
        assert sum(d.get('read_ios',0)for d in r['auxiliary']['devices'])>0,r
        assert r['auxiliary']['auxiliary_outcome']=='STOPPED'if cancel else r['primary_verdict']=='pass'
    if concurrent:
        Path('/control/user/client.json').write_text(json.dumps(results,indent=2));return
    if death:
        Path('/control/user/death.json').write_text(json.dumps(results,indent=2));return
    from Modules.lvs_storage_thermal_runtime import preview,rpc
    from dataclasses import replace
    rows=rpc('inspect',configuration=c.to_dict())['devices'];root=next(r for r in rows if r['system_drive'])
    denied = preview(replace(c, device_ids=[root['device_id']]))
    assert denied['status'] == 'BLOCKED' and not denied['runnable_devices'], denied
    results['system_access_blocked'] = True
    Path('/control/user/phase1.json').write_text(json.dumps(results,indent=2))
    end=time.monotonic()+120
    while not Path('/control/user/restart-ready').exists():
        if time.monotonic()>end:raise RuntimeError('fixture restart timeout')
        time.sleep(.2)
    assert preview(c)['status']=='READY'
    results['same_frontend_restart_verified']=True
    Path('/control/user/client.json').write_text(json.dumps(results,indent=2))


def run(bundle,identity,proof_only=False,concurrent_only=False):
    from __main__ import seal
    seal()
    from Modules.lvs_storage_thermal_transient import ROOT_STAGER,digest,ENV,systemctl
    from Modules.lvs_storage_thermal_recovery import blocker,read_state
    # Ordinary pre-existing operator, not a Thermal Assist service account.
    Path('/etc/passwd').write_text('root:x:0:0:root:/root:/bin/sh\noperator:x:1000:1000:operator:/control/user:/bin/sh\n')
    Path('/etc/group').write_text('root:x:0:\noperator:x:1000:\n')
    # No permanent worker account is provisioned. Record exact static databases.
    before={p:Path(p).read_bytes()for p in ('/etc/passwd','/etc/group')}
    # Guest-only sensor: data I/O is genuine, temperatures are synthetic.
    launcher=bundle/'launch.py';text=launcher.read_text();needle='if integrated_serve or integrated_client:\n'
    injection='''if integrated_serve or integrated_client:
 from Modules.lvs_storage_thermal_service import RuntimePolicy
 original=RuntimePolicy.runner
 def fixture(self):
  runner=original(self);runner.temperature=lambda row:dict(value_c=30.,critical_c=70.,warning_c=55.,complete=True,synthetic_VM_sensor=True);return runner
 RuntimePolicy.runner=fixture
'''
    launcher.write_text(text.replace(needle,injection))
    m=json.loads((bundle/'manifest.json').read_text());m['files']['launch.py']=digest(launcher)
    (bundle/'manifest.json').write_text(json.dumps(m));approved=digest(bundle/'manifest.json')
    import shutil
    source_input=Path('/control/user-source');shutil.copytree(bundle,source_input)
    for item in (source_input,*source_input.rglob('*')):os.chown(item,1000,1000)
    def invoke(source=source_input,approval=approved):
        return subprocess.run(['/usr/bin/python3','-I','-B','-c',ROOT_STAGER,str(source),approval,'1000',m['source']['digest']],env=dict(ENV,SUDO_UID='1000'),capture_output=True,text=True,timeout=90,umask=0o077)
    def start():
        result=invoke()
        if result.returncode:raise RuntimeError(result.stderr[-5000:])
        return json.loads(result.stdout)
    import socket
    negatives={}
    bad=Path('/control/bad-source');shutil.copytree(source_input,bad)
    for item in (bad,*bad.rglob('*')):os.chown(item,1000,1000)
    bm=json.loads((bad/'manifest.json').read_text());bm['source']['digest']='0'*64
    entry=bad/'runtime/Modules/lvs_storage_thermal_transient.py';original_entry=entry.read_bytes()
    entry.write_bytes(b"raise RuntimeError('UNTRUSTED SNAPSHOT CODE EXECUTED')\n"+original_entry)
    bm['files']['runtime/Modules/lvs_storage_thermal_transient.py']=digest(entry)
    (bad/'manifest.json').write_text(json.dumps(bm));r=invoke(bad,digest(bad/'manifest.json'))
    assert r.returncode and 'before import'in r.stderr and 'UNTRUSTED SNAPSHOT CODE EXECUTED'not in r.stderr;negatives['source_mismatch_before_import']=True
    entry.write_bytes(original_entry)
    bm=json.loads((bundle/'manifest.json').read_text());bm['backend']['fio_version']='fio-0'
    (bad/'manifest.json').write_text(json.dumps(bm));r=invoke(bad,digest(bad/'manifest.json'))
    assert r.returncode and 'version evidence mismatch'in r.stderr;negatives['failed_initialization']=True
    marker=Path('/var/lib/lvs-thermal/storage_thermal_recovery_required.json')
    assert not marker.exists()
    record=marker.parent/'installation-1000.json';record.write_text('retained fixture installation record')
    r=invoke();assert r.returncode and record.read_text()=='retained fixture installation record'
    negatives['installation_record_preserved']=True;record.unlink()
    # Existing root-service ownership is a separate conflict, never stopped by
    # production startup. Only the fixture stops its own legacy stand-in.
    subprocess.run(['/usr/bin/systemd-run','--quiet','--collect','--unit=lvs-thermal-1000','--property=Type=exec','/usr/bin/python3','-I','-B',str(bundle/'launch.py'),'--serve-integrated'],check=True)
    legacy=systemctl('show','lvs-thermal-1000.service','--property=MainPID','--value')
    r=invoke();assert r.returncode and systemctl('show','lvs-thermal-1000.service','--property=MainPID','--value')==legacy
    negatives['legacy_service_untouched']=True;systemctl('stop','lvs-thermal-1000.service')
    endpoint=Path('/run/lvs-thermal/1000.sock');endpoint.parent.mkdir(exist_ok=True);endpoint.parent.chmod(0o755)
    stale=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);stale.bind(str(endpoint));stale.close();ino=endpoint.stat().st_ino
    r=invoke();assert r.returncode and endpoint.stat().st_ino==ino
    negatives['unknown_stale_endpoint_preserved']=True;endpoint.unlink()
    if proof_only:
        assert not marker.exists()and all(Path(p).read_bytes()==value for p,value in before.items())
        return dict(contract='lvs.storage_thermal.transient_proofs_vm.v1',source=m['source'],negative_controls=negatives,no_admission=True)
    first=start();root=Path(first['root']);manifest=json.loads((root/'manifest.json').read_text());unit=manifest['unit']
    out=dict(contract='lvs.storage_thermal.transient_vm.v1',source=m['source'],startup=first,negative_controls=negatives)
    Path('/control/user').mkdir(exist_ok=True);os.chown('/control/user',1000,1000)
    end=time.monotonic()+20
    while not Path('/run/lvs-thermal/1000.sock').exists():
        if time.monotonic()>end:
            raise RuntimeError(systemctl('status',unit,check=False))
        time.sleep(.1)
    command=['/usr/bin/python3','-B','/lvs/scripts/storage_thermal_transient_probe.py','--client',identity]
    if concurrent_only:
        Path('/control/user/kill-ready').unlink(missing_ok=True)
        log=Path('/control/concurrent-client.log').open('w')
        active=subprocess.Popen(command+['--concurrent'],user=1000,group=1000,extra_groups=(),stdout=log,stderr=log,env=dict(PATH='/usr/bin:/bin',PYTHONPATH='/lvs'))
        end=time.monotonic()+60
        while not Path('/control/user/kill-ready').exists()and active.poll()is None:
            if time.monotonic()>end:raise RuntimeError('no active worker for concurrency proof')
            time.sleep(.1)
        assert active.poll()is None,Path('/control/concurrent-client.log').read_text()[-5000:]
        main=systemctl('show',unit,'--property=MainPID','--value')
        contender=subprocess.run(['/usr/bin/python3','-B','/lvs/scripts/storage_thermal_transient_probe.py','--inspect',identity],user=1000,group=1000,extra_groups=(),capture_output=True,text=True,env=dict(PATH='/usr/bin:/bin',PYTHONPATH='/lvs'),timeout=30)
        assert contender.returncode==0,contender.stderr
        assert systemctl('show',unit,'--property=MainPID','--value')==main
        active.wait(timeout=90);log.close();assert active.returncode==0,Path('/control/concurrent-client.log').read_text()[-5000:]
        r=json.loads(Path('/control/user/client.json').read_text())['normal'];a=r['auxiliary']
        assert a['cleanup_confirmed']and len(a['devices'])==1
        for d in a['devices']:
            assert d['read_ios']>0 and d['guard_confirmed']and d['provenance_confirmed']
            assert all(d[k]==0 for k in ('write_ios','discard_ios','flush_ios','errors'))
        out['client']=r;out['concurrent_readiness_blocked']=True
        out['canonical_CLEAN']=read_state(marker)['state']=='CLEAN'and not blocker(marker)
        end=time.monotonic()+50
        while root.exists()and time.monotonic()<end:time.sleep(.2)
        assert not root.exists();assert all(Path(p).read_bytes()==value for p,value in before.items())
        out['idle_cleanup']=True;out['contract']='lvs.storage_thermal.transient_concurrency_vm.v1'
        return out
    stdout=Path('/control/client.stdout').open('w');stderr=Path('/control/client.stderr').open('w')
    process=subprocess.Popen(command,user=1000,group=1000,extra_groups=(),stdout=stdout,stderr=stderr,env=dict(PATH='/usr/bin:/bin',PYTHONPATH='/lvs'))
    def until(predicate,seconds=180):
        end=time.monotonic()+seconds
        while not predicate():
            if time.monotonic()>end:raise RuntimeError('fixture deadline: '+Path('/control/client.stderr').read_text()[-3000:])
            time.sleep(.2)
    until(lambda:Path('/control/user/phase1.json').exists()or process.poll()is not None)
    assert process.poll()is None,Path('/control/client.stderr').read_text()[-6000:]
    marker=Path('/var/lib/lvs-thermal/storage_thermal_recovery_required.json')
    out['canonical_CLEAN']=read_state(marker)['state']=='CLEAN'and not blocker(marker)
    out['dynamic_identity']=all(Path(p).read_bytes()==value for p,value in before.items()) and manifest['worker_uid']!=1000
    out['guarded_execution']=True
    until(lambda:not root.exists(),50);out['idle_cleanup']=True
    until(lambda:systemctl('is-active',manifest['identity_unit'],check=False)!='active',10)
    out['identity_released_after_cleanup']=True
    second=start();second_root=Path(second['root'])
    until(lambda:Path('/run/lvs-thermal/1000.sock').exists(),20)
    Path('/control/user/restart-ready').touch();process.wait(timeout=30)
    stdout.close();stderr.close()
    assert process.returncode==0,Path('/control/client.stderr').read_text()[-6000:]
    out['client']=json.loads(Path('/control/user/client.json').read_text())
    until(lambda:not second_root.exists(),50)
    out['no_permanent_unit']=not Path('/etc/systemd/system'/Path(unit)).exists()
    third=start();third_root=Path(third['root']);until(lambda:Path('/run/lvs-thermal/1000.sock').exists(),20)
    Path('/control/user/kill-ready').unlink(missing_ok=True)
    death_out=Path('/control/death.stdout').open('w');death_err=Path('/control/death.stderr').open('w')
    death=subprocess.Popen(command+['--death'],user=1000,group=1000,extra_groups=(),stdout=death_out,stderr=death_err,env=dict(PATH='/usr/bin:/bin',PYTHONPATH='/lvs'))
    until(lambda:Path('/control/user/kill-ready').exists()or death.poll()is not None,60)
    assert death.poll()is None,Path('/control/death.stderr').read_text()[-5000:]
    systemctl('kill',third['unit'],'--kill-whom=main','--signal=SIGKILL')
    death.wait(timeout=90);death_out.close();death_err.close()
    assert death.returncode==0,Path('/control/death.stderr').read_text()[-6000:]
    out['death']=json.loads(Path('/control/user/death.json').read_text())
    proof=subprocess.check_output(['/usr/bin/python3','-I','-B','-c',"import sys,json;from pathlib import Path;sys.path.insert(0,'/lvs');from Modules.lvs_storage_thermal_recovery import blocker,read_state;p=Path('/var/lib/lvs-thermal/storage_thermal_recovery_required.json');print(json.dumps(dict(state=read_state(p)['state'],blocker=blocker(p))))"],text=True)
    out['fresh_process_recovery']=json.loads(proof)
    assert out['fresh_process_recovery']['state']=='ARMED'and out['fresh_process_recovery']['blocker']
    out['uncertain_runtime_retained']=third_root.exists();assert out['uncertain_runtime_retained']
    third_manifest=json.loads((third_root/'manifest.json').read_text())
    out['uncertain_identity_retained']=systemctl('is-active',third_manifest['identity_unit'],check=False)=='active';assert out['uncertain_identity_retained']
    assert invoke().returncode
    out['restart_refuses_ARMED']=True
    assert all(Path(p).read_bytes()==value for p,value in before.items())
    return out


def contender(identity):
    client_seal()
    from Modules.lvs_profile_models import ValidationProfile,StageConfig,StageModules,ModuleStorageThermal,ModuleCpu
    from Modules.lvs_run_launch import RunLaunchCoordinator,RunLaunchRequest
    from Modules.lvs_run_metadata import RunMetadata
    module=ModuleStorageThermal(enabled=True,access_mode='shared_readonly_opt_in',selection='individual',device_ids=[identity],rate_mode='advanced',iops=8,bandwidth_bytes_per_second=524288,aggregate_iops_limit=16,aggregate_bps_limit=1048576,temperature_limit_c=60)
    p=ValidationProfile('contender',stages=[StageConfig('contender','CPU',12,modules=StageModules(cpu=ModuleCpu(enabled=True),storage_thermal=module))])
    setup=SimpleNamespace(profile=p,profile_path=Path('/lvs/fixture.json'),metadata=RunMetadata(),heatsoak_minutes=0)
    plans=RunLaunchCoordinator(SimpleNamespace()).prepare_execution(RunLaunchRequest.from_setup(setup),privilege_manager=SimpleNamespace(sudo_noninteractive_ready=lambda:True,start_keepalive=lambda:None),authorize=lambda:False)
    assert plans and all(r['status']=='BLOCKED'and not r.get('runnable_devices') for r in plans.values()),plans
    assert any('recovery'in str(r.get('reasons')).lower()or'ownership'in str(r.get('reasons')).lower()for r in plans.values()),plans
    assert p._thermal_execution_preparation.get('lease')is None


if __name__=='__main__':
    if len(sys.argv)in (3,4)and sys.argv[1]=='--client':client(sys.argv[2],len(sys.argv)==4 and sys.argv[3]=='--death',len(sys.argv)==4 and sys.argv[3]=='--concurrent')
    elif len(sys.argv)==3 and sys.argv[1]=='--inspect':contender(sys.argv[2])
    elif len(sys.argv)==4 and sys.argv[1]=='--selected-root':selected_root_client(*sys.argv[2:])
    elif len(sys.argv)==4 and sys.argv[1]=='--selected-root-death':selected_root_death_client(*sys.argv[2:])
    elif len(sys.argv)==5 and sys.argv[1]=='--selected-data-pair':selected_data_client(*sys.argv[2:])
    else:raise SystemExit('sealed VM entry only')

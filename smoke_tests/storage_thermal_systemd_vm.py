"""Qualify first-use preparation and native systemd lifecycle with no guest disks.

Use the managed .venv on an x86-64 system with QEMU, native build tools, fio
3.42, and systemd binaries matching the kernel. Only the guest runs as root.
The fixture supplies an approved source identity for review-worktree testing,
and invokes the real root stager directly instead of transporting a password.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
from pathlib import Path
import pwd
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import traceback

SEAL = 'lvs_systemd_fixture=1'
SOURCE = Path('/work/input')
MARKER = Path('/var/lib/lvs-thermal/storage_thermal_recovery_required.json')
ACTOR = {'user': 1000, 'group': 1000, 'extra_groups': ()}
PASS_MARKER = 'LVS_SYSTEMD_FIXTURE_PASS'
INIT = """#!/usr/bin/python3 -B
import ctypes, os
lib = ctypes.CDLL(None, use_errno=True)
os.chmod('/', 0o755)
for path, kind, flags, options in (
    ('/proc', 'proc', 14, None), ('/sys', 'sysfs', 14, None),
    ('/dev', 'devtmpfs', 2, b'mode=0755'), ('/run', 'tmpfs', 6, b'mode=0755'),
    ('/dev/shm', 'tmpfs', 14, b'mode=1777'),
    ('/dev/pts', 'devpts', 10, b'mode=0620,ptmxmode=0666'),
    ('/tmp', 'tmpfs', 6, b'mode=1777'), ('/sys/fs/cgroup', 'cgroup2', 14, None),
):
    os.makedirs(path, exist_ok=True)
    if lib.mount(kind.encode(), path.encode(), kind.encode(), flags, options):
        raise OSError(ctypes.get_errno(), path)
os.execv('/usr/lib/systemd/systemd', ['/usr/lib/systemd/systemd'])
"""


def verify_seal(uid):
    if (os.getuid() != uid or Path('/proc/1/comm').read_text().strip() != 'systemd'
            or SEAL not in Path('/proc/cmdline').read_text().split()
            or Path('/work/fixture-seal').read_text() != SEAL
            or 'QEMU' not in Path('/sys/class/dmi/id/sys_vendor').read_text()
            or any(line.split() and line.split()[0].isdecimal()
                   for line in Path('/proc/partitions').read_text().splitlines())):
        raise RuntimeError('outside the sealed, diskless systemd fixture')


def guest_inspect():
    verify_seal(1000)
    sys.path.insert(0, str(SOURCE / 'runtime'))
    from contextlib import closing
    from Modules.lvs_storage_thermal import ThermalConfig
    from Modules.lvs_storage_thermal_runtime import TRANSIENT_TOOLS, rpc
    from Modules.lvs_storage_thermal_transient import Hold

    manifest = json.loads((SOURCE / 'manifest.json').read_text())
    health = rpc('health')
    fio = Path(health['root']) / 'runtime/build/fio'
    info = fio.stat()
    assert info.st_uid == 0 and info.st_mode & 0o777 == 0o711 and os.access(fio, os.X_OK)
    try:
        fio.read_bytes()
    except PermissionError:
        pass
    else:
        raise AssertionError('operator read the execute-only fio')
    with closing(Hold(generation=health['generation'], source=manifest['source'])) as hold:
        assert hold.is_current()
        readiness = rpc('inspect', configuration=ThermalConfig().to_dict())
        expected = {key: manifest['files'][key] for key in TRANSIENT_TOOLS}
        assert readiness['installed_runtime']['verified_tools'] == expected
        assert not readiness.get('runnable_devices')
        assert health['system_worker_ready'] and not health['system_worker_reason']
        system = ThermalConfig(access_mode='shared_readonly_opt_in', selection='individual',
                               device_ids=['fixture-system'], system_device_ids=['fixture-system'],
                               control_plane_colocation=True, temperature_limit_c=50,
                               aggregate_iops_limit=8, aggregate_bps_limit=524288)
        try:
            denied = rpc('inspect', configuration=system.to_dict())
        except OSError as error:
            assert 'not authoritatively resolved' in str(error), error
        else:
            assert denied['status'] == 'BLOCKED' and not denied['runnable_devices'], denied
    print(health['generation'])


def wait(test, name, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if test():
            return
        time.sleep(.1)
    raise AssertionError('Timed out waiting for ' + name)


def guest_lifecycle():
    verify_seal(0)
    sys.path.insert(0, str(SOURCE / 'runtime'))
    from Modules.lvs_storage_thermal_transient import ROOT_STAGER, digest, ENV, systemctl, verify_identity
    from Modules.lvs_storage_thermal_recovery import RecoveryScope, read_state, blocker

    def invoke(source=SOURCE):
        return subprocess.run(
            ['/usr/bin/python3', '-I', '-B', '-c', ROOT_STAGER, str(source),
             digest(source / 'manifest.json'), '1000', json.loads((SOURCE / 'manifest.json').read_text())['source']['digest']], env=dict(ENV, SUDO_UID='1000'),
            capture_output=True, text=True, timeout=90, umask=0o077)

    def lookup(name):
        try:
            return pwd.getpwnam(name)
        except KeyError:
            return None

    def inspect():
        result = subprocess.run(['/usr/bin/python3', '-B', __file__, '--guest-inspect'],
                                capture_output=True, text=True, timeout=20, **ACTOR)
        assert result.returncode == 0, result.stderr
        return result.stdout.strip()

    endpoint = Path('/run/lvs-thermal/1000.sock')

    def start():
        result = invoke()
        assert result.returncode == 0, result.stderr
        started = json.loads(result.stdout)
        root = Path(started['root'])
        manifest = json.loads((root / 'manifest.json').read_text())
        identity = manifest['identity_unit'].removesuffix('.service')
        wait(endpoint.is_socket, 'authenticated endpoint', 15)
        assert lookup(identity).pw_uid == started['worker_uid']
        verify_identity(manifest)
        replacement = 'f' * 32 if manifest['identity_invocation'] != 'f' * 32 else 'e' * 32
        try:
            verify_identity(dict(manifest, identity_invocation=replacement))
        except ValueError as error:
            assert 'invocation' in str(error), error
        else:
            raise AssertionError('Substituted reservation invocation was accepted')
        return root, manifest['unit'], identity

    for entry in (SOURCE, *SOURCE.rglob('*')):
        os.chown(entry, 1000, 1000)
    account_db = {path: path.read_bytes() for path in (Path('/etc/passwd'), Path('/etc/group'))}
    assert not MARKER.parent.exists() and not endpoint.parent.exists()
    assert 'lvs-thermal-' not in systemctl('list-unit-files', '--no-legend')
    root, _, identity = start()
    generation = inspect()
    assert 'ownership conflicts' in invoke().stderr
    assert inspect() == generation
    print('PASS first startup, dynamic NSS identity, execute-only fio, authenticated inspection, competing startup', flush=True)

    wait(lambda: not root.exists() and lookup(identity) is None, 'idle shutdown and release', 45)
    assert not endpoint.exists() and not MARKER.exists()
    print('PASS idle shutdown released the endpoint, snapshot and temporary identity', flush=True)

    root, unit, identity = start()
    assert inspect() != generation
    systemctl('stop', unit)
    wait(lambda: not root.exists() and lookup(identity) is None, 'orderly stop and release', 20)
    print('PASS second startup created a fresh generation and cleaned up on orderly stop', flush=True)

    bad = Path('/work/invalid-tool')
    shutil.copytree(SOURCE, bad)
    guard = bad / 'runtime/build/storage_thermal_guard'
    shutil.copyfile('/usr/bin/true', guard)
    manifest = json.loads((bad / 'manifest.json').read_text())
    manifest['files']['runtime/build/storage_thermal_guard'] = digest(guard)
    (bad / 'manifest.json').write_text(json.dumps(manifest))
    for entry in (bad, *bad.rglob('*')):
        os.chown(entry, 1000, 1000)
    result = invoke(bad)
    assert result.returncode and 'Temporary worker protection not verified' in result.stderr, result.stderr
    assert 'lvs-ta-' not in systemctl('list-units', '--all', '--plain', '--no-legend')
    assert not MARKER.exists()
    print('PASS qualification failure released the real pre-supervisor reservation', flush=True)

    old = Path('/etc/systemd/system/lvs-thermal-2000.service')
    legacy = '[Service]\nExecStart=/usr/bin/true\n'
    old.write_text(legacy)
    systemctl('daemon-reload')
    result = invoke()
    assert result.returncode and 'requires separately approved retirement' in result.stderr, result.stderr
    assert stat.S_ISREG(old.lstat().st_mode) and old.read_text() == legacy
    old.unlink()
    old.symlink_to('/dev/null')
    systemctl('daemon-reload')
    root, unit, identity = start()
    assert inspect() and old.readlink() == Path('/dev/null')
    print('PASS legacy unit refused unchanged; retained mask allowed startup', flush=True)

    scope = RecoveryScope(MARKER)
    scope.enter(evidence_directory='/work/diskless-armed-fixture')
    scope.close()
    assert read_state(MARKER)['state'] == 'ARMED'
    systemctl('stop', unit, check=False)
    assert root.is_dir() and lookup(identity) is not None
    result = invoke()
    assert result.returncode and ('Canonical recovery blocks startup' in result.stderr or 'ownership conflicts' in result.stderr)
    assert blocker(MARKER) and read_state(MARKER)['state'] == 'ARMED'
    assert all(path.read_bytes() == data for path, data in account_db.items())
    print('PASS simulated ARMED intent blocked fresh startup and retained the identity', flush=True)
    print(PASS_MARKER, flush=True)


def build_candidate(directory, *, bundled_fio=False):
    from contextlib import ExitStack
    from unittest.mock import patch
    from Modules import lvs_storage_thermal_transient as transient
    from Modules.lvs_storage_thermal_fio import ARCHIVE
    from Modules.lvs_source_provenance import _source_snapshot

    checkout = directory / 'checkout'
    repo = transient.ROOT
    source, inventory = _source_snapshot(repo)
    for relative in (*inventory, 'scripts/storage_thermal_acceptance.py', ARCHIVE):
        target = checkout / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(repo / relative, target)
    assert _source_snapshot(checkout)[0] == source
    # The test operates on an exact source copy without writing Git objects.
    provenance = dict(source=source, git=dict(
        scoped_commit_match=True, tracked_worktree_state='clean', commit='a' * 40))
    real_tool = transient.tool
    def tool_without_fio(name):
        if name == 'fio':
            raise FileNotFoundError('fixture has no qualified system fio')
        return real_tool(name)

    with ExitStack() as stack:
        stack.enter_context(patch.object(transient, 'ROOT', checkout))
        stack.enter_context(patch('Modules.lvs_source_provenance.collect_source_provenance', return_value=provenance))
        if bundled_fio:
            stack.enter_context(patch.object(transient, 'tool', side_effect=tool_without_fio))
        assert transient.session_inputs()['source'] == source
        assert not (checkout / 'build').exists()
        candidate = transient.prepare_candidate()
        assert ('fio_origin' in candidate['build']) == bundled_fio
        assert transient.prepare_candidate(previous=candidate) is candidate
        assert not (checkout / 'build/thermal-runtime').exists()
    print('PASS unprivileged first-use build, native proofs and verified reuse without legacy cache', flush=True)
    return Path(candidate['bundle'])


def configure_guest(root, candidate):
    def copy(path):
        target = root / path.lstrip('/')
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(path, target)

    binaries = ('/usr/lib/systemd/systemd', '/usr/lib/systemd/systemd-executor',
                '/usr/bin/systemd-run', '/usr/bin/systemctl', '/usr/bin/true')
    # These dependencies are loaded dynamically by Fedora's systemd. The normal
    # installed OS supplies them without LVS modifying its package inventory.
    libraries = ('libnss_systemd.so.2', 'libmount.so.1', 'libseccomp.so.2', 'libaudit.so.1')
    for binary in (*binaries, *('/usr/lib64/' + lib for lib in libraries)):
        copy(binary)
    for binary in (*binaries, *('/usr/lib64/' + lib for lib in libraries),
                   str(candidate / 'runtime/build/fio')):
        for line in subprocess.check_output(['ldd', binary], text=True).splitlines():
            library = line.split('=>')[-1].strip().split()[0]
            if library.startswith('/'):
                copy(library)
            elif library == 'not':
                raise RuntimeError(line)
    for name in ('etc/systemd/system', 'sys', 'var/lib', 'var/log', 'var/tmp', 'tmp', 'root', 'home'):
        (root / name).mkdir(parents=True, exist_ok=True)
    (root / 'var/tmp').chmod(0o1777)
    (root / 'etc/os-release').write_text('ID=lvs-fixture\n')
    (root / 'etc/machine-id').write_text('c' * 32 + '\n')
    (root / 'etc/nsswitch.conf').write_text('passwd: files systemd\ngroup: files systemd\n')
    (root / 'etc/passwd').write_text('root:x:0:0:root:/root:/usr/bin/false\noperator:x:1000:1000:operator:/work:/usr/bin/false\n')
    (root / 'etc/group').write_text('root:x:0:\noperator:x:1000:\n')
    (root / 'etc/systemd/system/lvs-fixture.service').write_text(
        '[Unit]\nDefaultDependencies=no\n[Service]\nType=oneshot\nStandardOutput=tty\n'
        'StandardError=tty\nTTYPath=/dev/console\nExecStart=/usr/bin/python3 -B /work/lifecycle.py --guest\n')
    shutil.copyfile(__file__, root / 'work/lifecycle.py')
    shutil.copytree(candidate, root / 'work/input')
    (root / 'work/fixture-seal').write_text(SEAL)
    (root / 'init').write_text(INIT)
    (root / 'init').chmod(0o755)


def main():
    if sys.argv[1:] == ['--guest-inspect']:
        guest_inspect()
        return
    if sys.argv[1:] == ['--guest']:
        verify_seal(0)
        try:
            guest_lifecycle()
        except BaseException:
            traceback.print_exc()
        finally:
            ctypes.CDLL(None).reboot(0x4321FEDC)
        return

    if os.getuid() == 0:
        raise RuntimeError('Run the host harness as the ordinary operator')
    from smoke_tests.storage_thermal_permissions_vm import make_image

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kernel', required=True, type=Path)
    parser.add_argument('--bundled-fio', action='store_true', help='exercise the private fio fallback')
    args = parser.parse_args()
    with TemporaryDirectory(prefix='lvs-systemd-vm-') as directory:
        work = Path(directory)
        candidate = build_candidate(work, bundled_fio=args.bundled_fio)
        image = work / 'fixture.cpio.gz'
        make_image(work / 'rootfs', image, None, configure=lambda root: configure_guest(root, candidate))
        result = subprocess.run([
            'qemu-system-x86_64', '-machine', 'accel=tcg', '-cpu', 'max', '-m', '768', '-nodefaults',
            '-display', 'none', '-monitor', 'none', '-serial', 'stdio', '-nic', 'none',
            '-no-reboot', '-kernel', str(args.kernel), '-initrd', str(image),
            '-append', f'console=ttyS0 quiet panic=-1 random.trust_cpu=on {SEAL} '
                       'systemd.unit=lvs-fixture.service systemd.log_target=console',
        ], check=False, capture_output=True, text=True, timeout=180)
        print(result.stdout, end='')
        if result.returncode or PASS_MARKER not in result.stdout:
            raise SystemExit(result.stderr or 'Native systemd fixture did not pass')


if __name__ == '__main__':
    main()

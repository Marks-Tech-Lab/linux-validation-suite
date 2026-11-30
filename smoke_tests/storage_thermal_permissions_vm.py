"""Exercise the transient tool boundary in a diskless, networkless QEMU guest.

Run with the LVS .venv and an existing x86-64 kernel that supports initramfs.
The guest tests use real Unix credentials and file permissions, with no block
devices or installed services. Readiness's hardware-only dependencies are fixtures.
"""
from __future__ import annotations

import argparse
import ast
import gzip
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import sysconfig
from tempfile import TemporaryDirectory

SEAL = 'lvs_thermal_permissions_fixture=1'
SEAL_FILE = Path('/lvs-permission-guest-seal')


def guest():
    from hashlib import sha256
    import socket
    from types import SimpleNamespace
    from unittest.mock import patch

    from Modules import lvs_storage_thermal_runtime as runtime
    from Modules import lvs_storage_thermal_service as service
    from Modules.lvs_storage_thermal import ThermalConfig
    from Modules.lvs_storage_thermal_transient import Hold

    assert SEAL in Path('/proc/cmdline').read_text().split() and os.getuid() == 0
    assert not any(line.split() and line.split()[0].isdecimal()
                   for line in Path('/proc/partitions').read_text().splitlines())
    owner = 1000
    source = {'digest': 'guest-source'}
    generation = 'a' * 32
    root = runtime.TRANSIENT_BASE / 'guest'
    (root / 'runtime/build').mkdir(parents=True, mode=0o755)
    runtime.SOCKET_ROOT.mkdir(mode=0o755)
    fio = root / 'runtime/build/fio'
    endpoint = runtime.endpoint(owner)
    config = ThermalConfig()
    tools = {}
    for name in runtime.TRANSIENT_TOOLS:
        contents = Path('/usr/bin/python3').read_bytes() if root / name == fio else name.encode()
        (root / name).write_bytes(contents)
        tools[name] = sha256(contents).hexdigest()
    fio.chmod(0o711)
    manifest = dict(uid=owner, gid=owner, source=source, runtime_mode=runtime.TRANSIENT_MODE, files=tools)

    def client(case):
        os.setgroups([])
        os.setgid(owner)
        os.setuid(owner)
        assert os.stat(fio).st_uid == 0 and os.stat(fio).st_mode & 0o777 == 0o711
        assert os.access(fio, os.X_OK)
        try:
            fio.read_bytes()
        except PermissionError:
            pass
        else:
            raise AssertionError('operator read protected fio')
        if case.startswith('hold-'):
            try:
                hold = Hold(generation='b' * 32 if case == 'hold-stale' else generation, source=source)
            except OSError as error:
                assert case == 'hold-stale' and 'changed before hold' in str(error)
            else:
                try:
                    assert case == 'hold-ready' and hold.is_current()
                finally:
                    hold.close()
            return
        expected = dict(tools)
        if case == 'wrong-candidate':
            expected['runtime/build/fio'] = '0' * 64
        wanted = ('b' * 32) if case == 'stale-generation' else generation
        with patch('Modules.lvs_source_provenance._source_snapshot', return_value=(source, {})), \
             patch('Modules.lvs_storage_thermal_launch.ready', return_value=False), \
             patch('Modules.lvs_storage_thermal_launch.prepare') as load:
            try:
                candidate = dict(source=source, tools=expected)
                if case == 'baseline':
                    namespace = vars(runtime).copy()
                    exec(Path('/work/baseline.py').read_text(), namespace)
                    namespace['_preview'](config, expected_runtime=candidate)
                else:
                    plan = runtime.preview(config, expected_runtime=candidate, generation=wanted)
            except (OSError, ValueError) as error:
                expected_errors = {
                    'wrong-candidate': 'approved candidate',
                    'stale-generation': 'generation changed',
                    'substituted-bytes': 'Installed runtime tool changed',
                    'unauthenticated': 'runtime peer is not root',
                    'baseline': 'Permission denied',
                }
                assert case in expected_errors and expected_errors[case] in str(error), (case, error)
                load.assert_not_called()
            else:
                assert case == 'ready' and plan['execution_ready']
                load.assert_called_once_with(root / 'runtime/build', allow_build=False)

    cases = ['ready', 'wrong-candidate', 'stale-generation', 'hold-ready', 'hold-stale',
             'substituted-bytes', 'unauthenticated']
    if Path('/work/baseline.py').exists():
        cases.insert(0, 'baseline')
    for case in cases:
        if case == 'substituted-bytes':
            fio.write_bytes(b'substituted')
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        if case == 'unauthenticated':
            # Bind under a non-root fsuid is insufficient for SO_PEERCRED.
            # Create the listener after dropping the actual uid in this child.
            listener.close()
            read_fd, write_fd = os.pipe()
            server_pid = os.fork()
            if server_pid == 0:
                os.close(read_fd)
                os.setgroups([])
                os.setgid(owner)
                os.setuid(owner)
                fake = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                fake.bind('/run/unprivileged/false-peer')
                fake.listen(1)
                os.write(write_fd, b'1')
                conn, _ = fake.accept()
                conn.close()
                os._exit(0)
            os.close(write_fd)
            assert os.read(read_fd, 1) == b'1'
            os.close(read_fd)
            os.rename('/run/unprivileged/false-peer', endpoint)
        else:
            listener.bind(str(endpoint))
            listener.listen(1)
            server_pid = os.fork()
            if server_pid == 0:
                conn, _ = listener.accept()
                os.dup2(conn.fileno(), 0)
                runner = SimpleNamespace(targets=SimpleNamespace(output_safe=lambda *_: None))
                with patch.object(service.RuntimePolicy, 'installation_reason', return_value=''), \
                     patch.object(service.RuntimePolicy, 'runner', return_value=runner), \
                     patch('Modules.lvs_storage_thermal_stage.inspect_stage', return_value={'status': 'READY'}), \
                     patch('Modules.lvs_storage_thermal_launch.prepare'):
                    service.client(root, manifest, generation)
                os._exit(0)
            listener.close()
        endpoint.chmod(0o660)
        os.chown(endpoint, 0, owner)
        pid = os.fork()
        if pid == 0:
            import traceback
            try:
                client(case)
            except BaseException:
                traceback.print_exc()
                os._exit(1)
            os._exit(0)
        _, status = os.waitpid(pid, 0)
        assert status == 0, case
        assert os.waitpid(server_pid, 0)[1] == 0
        endpoint.unlink()
        print('PASS guest:', case, flush=True)


def guest_init():
    import ctypes
    import traceback

    if os.getpid() != 1 or not SEAL_FILE.is_file() or SEAL_FILE.read_text() != SEAL:
        raise RuntimeError('outside the diskless fixture initramfs')
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.mount(b'proc', b'/proc', b'proc', 0, None) != 0:
        raise RuntimeError('could not mount the fixture proc filesystem')
    if (SEAL not in Path('/proc/cmdline').read_text().split()
            or any(line.split() and line.split()[0].isdecimal()
                   for line in Path('/proc/partitions').read_text().splitlines())):
        raise RuntimeError('outside the sealed, diskless fixture boot')
    try:
        Path('/').chmod(0o755)
        Path('/run/unprivileged').mkdir()
        os.chown('/run/unprivileged', 1000, 1000)
        pid = os.fork()
        if pid == 0:
            try:
                guest()
            except BaseException:
                traceback.print_exc()
                os._exit(1)
            os._exit(0)
        if os.waitpid(pid, 0)[1] == 0:
            print('LVS_PERMISSION_GUEST_PASS', flush=True)
    finally:
        libc.reboot(0x4321FEDC)


def make_image(root, image, baseline, *, configure=None):
    python = Path(sys.executable).resolve()
    stdlib = Path(sysconfig.get_path('stdlib'))
    guest_python = Path('/usr/bin/python3')
    (root / 'usr/bin').mkdir(parents=True)
    shutil.copyfile(python, root / 'usr/bin/python3')
    (root / 'usr/bin/python3').chmod(0o755)
    shutil.copytree(stdlib, root / 'usr/lib' / stdlib.name, ignore=shutil.ignore_patterns(
        '__pycache__', 'site-packages', 'test', 'tests', 'config-*'))
    for binary in [python, *stdlib.glob('lib-dynload/*.so')]:
        reply = subprocess.check_output(['ldd', str(binary)], text=True)
        for line in reply.splitlines():
            library = line.split('=>')[-1].strip().split()[0]
            if library.startswith('/'):
                destination = root / library.lstrip('/')
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(library, destination)
    repo = Path(__file__).resolve().parents[1]
    (root / 'work').mkdir()
    shutil.copytree(repo / 'Modules', root / 'work/Modules', ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copyfile(__file__, root / 'work/fixture.py')
    if baseline:
        source = subprocess.check_output(
            ['git', 'show', f'{baseline}:Modules/lvs_storage_thermal_runtime.py'], cwd=repo, text=True)
        function = next(node for node in ast.parse(source).body
                        if isinstance(node, ast.FunctionDef) and node.name == '_preview')
        (root / 'work/baseline.py').write_text(ast.get_source_segment(source, function))
    (root / 'init').write_text(
        f'#!{guest_python} -B\nimport os, sys\nos.chdir("/work")\n'
        'sys.path.insert(0, "/work")\nfrom fixture import guest_init\nguest_init()\n')
    (root / 'init').chmod(0o755)
    (root / SEAL_FILE.name).write_text(SEAL)
    for name in ('proc', 'run', 'dev'):
        (root / name).mkdir()
    if configure is not None:
        configure(root)
    write_image(root, image)


def write_image(root, image):
    with gzip.open(image, 'wb', compresslevel=1) as archive:
        def entry(name, mode, data=b'', major=0, minor=0):
            name = name.encode() + b'\0'
            fields = (1, mode, 0, 0, 1, 0, len(data), 0, 0, major, minor, len(name), 0)
            record = b'070701' + ''.join(f'{field:08x}' for field in fields).encode() + name
            archive.write(record + b'\0' * (-len(record) % 4))
            archive.write(data + b'\0' * (-len(data) % 4))

        for path in sorted(root.rglob('*')):
            mode = path.lstat().st_mode
            data = os.readlink(path).encode() if path.is_symlink() else path.read_bytes() if path.is_file() else b''
            entry(path.relative_to(root).as_posix(), mode, data)
        entry('dev/console', stat.S_IFCHR | 0o600, major=5, minor=1)
        entry('dev/null', stat.S_IFCHR | 0o666, major=1, minor=3)
        entry('dev/urandom', stat.S_IFCHR | 0o666, major=1, minor=9)
        entry('TRAILER!!!', 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kernel', type=Path, required=True)
    parser.add_argument('--baseline', help='Reproduce the failure with the historical client function')
    args = parser.parse_args()
    with TemporaryDirectory(prefix='lvs-permission-vm-') as directory:
        root = Path(directory)
        image = root / 'fixture.cpio.gz'
        make_image(root / 'rootfs', image, args.baseline)
        result = subprocess.run([
            'qemu-system-x86_64', '-machine', 'accel=tcg', '-cpu', 'max', '-m', '512', '-nodefaults',
            '-display', 'none', '-monitor', 'none', '-serial', 'stdio', '-nic', 'none',
            '-no-reboot', '-kernel', str(args.kernel), '-initrd', str(image),
            '-append', f'console=ttyS0 quiet panic=-1 random.trust_cpu=on PYTHONHASHSEED=0 {SEAL}',
        ], check=False, capture_output=True, text=True, timeout=120)
        print(result.stdout, end='')
        if result.returncode or 'LVS_PERMISSION_GUEST_PASS' not in result.stdout:
            raise SystemExit(result.stderr or 'Guest fixture did not pass')


if __name__ == '__main__':
    main()

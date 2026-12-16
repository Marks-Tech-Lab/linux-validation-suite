"""Offline package database and readiness fixtures. No package operation is applied."""
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

from Modules.lvs_system_dependencies import (
    capability, capability_inventory, inspect_system_dependencies, readiness_lines, resolve_plan,
)
from Modules.lvs_system_package_managers import (
    PackageManager, QuerySession, QueryUnavailable, discover_managers, management_context,
)
from smoke_tests.environment_wave1_checks import prepared


def response(args, stdout='', code=0, stderr=''):
    return subprocess.CompletedProcess(args, code, stdout, stderr)


class Commands:
    def __init__(self, root, callback):
        self.scratch = root
        self.callback = callback
        self.deadline = time.monotonic() + 30
        self.calls = []

    def run(self, args, **_kwargs):
        self.calls.append(list(args))
        assert not {'install', 'upgrade', '--refresh', '-Sy', 'update', 'sudo', 'refresh'}.intersection(args)
        return self.callback(args)


def tools(*names):
    return lambda name: '/usr/bin/' + name if name in names else None


def write(root, filename, data=''):
    path = root / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data)
    return path


def run_system_dependency_context_checks():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        write(root, 'proc/1/comm', 'systemd\n')
        write(root, 'proc/self/mountinfo', '1 0 0:1 / / rw - ext4 /dev/vda1 rw\n')
        query = Commands(root, lambda args: response(args, code=1))
        no_tools = tools()
        assert management_context(query, root, no_tools)['kind'] == 'mutable_native'
        pid_root = root / 'proc/1/root'
        pid_root.symlink_to(root / 'proc')
        assert management_context(query, root, no_tools)['kind'] == 'ambiguous'
        pid_root.unlink()
        write(root, 'run/ostree-booted')
        assert management_context(query, root, no_tools)['kind'] == 'image_based'
        marker = write(root, 'run/.containerenv')
        assert management_context(query, root, no_tools)['kind'] == 'container'
        marker.unlink()
        (root / 'run/ostree-booted').unlink()
        write(root, 'proc/self/mountinfo', '1 0 0:1 / / rw - overlay overlay rw\n')
        assert management_context(query, root, no_tools)['kind'] == 'ambiguous'
        write(root, 'proc/1/cgroup', '0::/kubepods/pod-example\n')
        assert management_context(query, root, no_tools)['kind'] == 'container'


def run_system_manager_authority_checks():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        write(root, 'usr/lib/os-release', 'ID=fedora\n')
        apt = tools('apt-get', 'apt-cache', 'dpkg-query')
        combined = tools('apt-get', 'apt-cache', 'dpkg-query', 'pacman')

        def working(args):
            return response(args, 'native package metadata\n')

        query = Commands(root, working)
        mutable = {'kind': 'mutable_native', 'target': 'current_root'}
        _, managers, chosen, status = discover_managers(query, mutable, apt, root)
        assert status == 'selected' and chosen.name == 'apt-get', managers
        assert managers[0]['functional'] and managers[0]['authority'] == 'mutable_native'
        _, _, chosen, status = discover_managers(query, mutable, combined, root)
        assert status == 'ambiguous_managers' and chosen is None
        for context in ('ambiguous', 'image_based'):
            _, _, chosen, status = discover_managers(query, {'kind': context}, apt, root)
            assert chosen is None and status in ('image_managed', 'authority_unverified')
        _, managers, chosen, status = discover_managers(query, {'kind': 'container'}, apt, root)
        assert status == 'selected' and managers[0]['authority'] == 'container'
        broken = Commands(root, lambda args: response(args, code=2, stderr='database error'))
        _, managers, chosen, status = discover_managers(broken, mutable, apt, root)
        assert status == 'authority_unverified' and chosen is None
        assert managers[0]['available'] and managers[0]['functional'] is False
        _, managers, chosen, status = discover_managers(query, mutable, tools(), root)
        assert chosen is None and status == 'authority_unverified'

        def image(args):
            if args[0].endswith('/systemctl'):
                return response(args, code=3)
            if args[0].endswith('/bootc'):
                return response(args, code=1, stderr='requires root privilege')
            assert args[-3:] == ['admin', 'status', '--json']
            return response(args, '{"deployments": [{"booted": true}]}')

        image_query = Commands(root, image)
        context, managers, chosen, status = discover_managers(
            image_query, {'kind': 'image_based'}, tools('bootc', 'rpm-ostree', 'systemctl', 'ostree'), root)
        assert status == 'image_managed' and chosen is None and context['image_managers'] == ['ostree']
        assert not any(args[0].endswith('/rpm-ostree') for args in image_query.calls)
        assert next(record for record in managers if record['name'] == 'bootc')['query_status'] == 'insufficient_privileges'


def run_system_provider_query_checks():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        row = capability('fio', 'fio', 'optional', 'missing', files=('/usr/bin/fio',),
                         packages={'apt-get': ('fio',), 'apk': ('fio',), 'pacman': ('fio',)}, apk_virtual='cmd:fio')
        apt_policy = ('Package files:\n 500 https://archive.example stable/main amd64 Packages\n'
                      ' 100 /var/lib/dpkg/status\n')

        def apt(args):
            if 'madison' in args:
                return response(args, ' fio | 3.42-1 | https://archive.example stable/main amd64 Packages\n')
            if 'fio' in args:
                return response(args, 'fio:\n  Installed: (none)\n  Candidate: 3.42-1\n')
            return response(args, apt_policy)

        manager = PackageManager('apt-get', '/usr/bin/apt-get', Commands(root, apt), tools('apt-cache'), root)
        assert manager.metadata() == 'cached'
        assert manager.providers(row) == (['fio'], [], True)
        assert all('Dir::Cache::pkgcache=' in call for call in manager.query.calls)
        expired = write(root, 'var/lib/apt/lists/fixture_InRelease', 'Valid-Until: Mon, 01 Jan 2024 00:00:00 UTC\n')
        assert manager.metadata() == 'expired'
        expired.unlink()
        manager.query = Commands(root, lambda args: response(args, ' 100 /var/lib/dpkg/status\n'))
        assert manager.metadata() == 'unavailable'
        manager.query = Commands(root, lambda args: response(
            args, 'fio:\n  Installed: 3.42-1\n  Candidate: 3.42-1\n' if 'policy' in args else ''))
        assert manager.providers(row) == ([], ['fio'], True)

        def rpm(args):
            if args[0].endswith('/rpm'):
                return response(args, 'aarch64\n') if '--eval' in args else response(args, code=1)
            if 'filesystem' in args:
                return response(args, 'filesystem\n')
            assert '--arch=aarch64,noarch' in args and '--whatprovides' in args
            return response(args, 'fio\nalternate-fio\n')
        for version, option in [('dnf4', '--noplugins'), ('dnf5', '--no-plugins')]:
            query = Commands(root, rpm)
            manager = PackageManager(version, '/usr/bin/' + version, query, tools('rpm'), root)
            assert manager.metadata() == 'cached'
            assert manager.providers(row) == (['alternate-fio', 'fio'], [], True)
            assert any('--cacheonly' in args and option in args for args in query.calls)

        def pacman(args):
            if '--repo-list' in args:
                return response(args, 'extra\n')
            if '-F' in args:
                return response(args, '\0'.join(('extra', 'fio', '3.42', 'usr/bin/fio')) + '\n')
            if '-Si' in args:
                return response(args, 'Name            : fio\n')
            return response(args, code=1)
        manager = PackageManager('pacman', '/usr/bin/pacman', Commands(root, pacman), tools('pacman-conf'), root)
        assert manager.metadata() == 'unavailable'
        write(root, 'var/lib/pacman/sync/extra.db')
        write(root, 'var/lib/pacman/sync/extra.files')
        assert manager.metadata() == 'cached'
        assert manager.providers(row) == (['fio'], [], True)

        def zypp(args):
            if 'repos' in args:
                return response(args, '<stream><repo alias="oss" enabled="1"/></stream>')
            assert '--no-refresh' in args and '--repo=oss' in args
            return response(args, '<stream><solvable name="fio" status="not-installed"/></stream>')
        write(root, 'var/cache/zypp/solv/oss/solv')
        manager = PackageManager('zypper', '/usr/bin/zypper', Commands(root, zypp), tools(), root)
        assert manager.metadata() == 'cached'
        assert manager.providers(row) == (['fio'], [], True)

        for major in (2, 3):
            def apk(args):
                assert '--no-network' in args
                if '--version' in args:
                    return response(args, f'apk-tools {major}.0.0')
                if 'query' in args:
                    assert '--all-matches' in args and 'cmd:fio' in args
                    return response(args, '[{"name":"fio"}]')
                if 'search' in args:
                    return response(args, 'fio\n')
                assert 'policy' in args
                return response(args, args[-1] + ' policy:\n  1.0:\n    @main https://cache.example/main\n')
            manager = PackageManager('apk', '/usr/bin/apk', Commands(root, apk), tools(), root)
            assert manager.metadata() == 'cached'
            assert manager.providers(row) == (['fio'], [], True)


def run_system_dependency_plan_checks():
    class Manager:
        name = family = 'apt-get'
        path = '/usr/bin/apt-get'
        def __init__(self, metadata):
            self.state = metadata
            self.queries = []
        def metadata(self):
            self.queries.append('metadata')
            return self.state
        def installed_providers(self, row):
            return ['broken'] if row['id'] == 'broken' else []
        def providers(self, row):
            self.queries.append(row['id'])
            return {'one': (['pkg'], [], True), 'multiple': (['pkg', 'other'], [], True),
                    'missing': ([], [], True), 'unknown': ([], [], False),
                    'broken': (['repair'], [], True)}[row['id']]

    all_rows = [capability(name, name, 'required', 'missing', files=('/usr/bin/test',))
                for name in ('one', 'multiple', 'missing', 'unknown', 'broken')]
    all_rows += [capability(state, state, 'recommended', state, files=('/usr/bin/test',))
                 for state in ('satisfied', 'not_applicable', 'insufficient_privileges', 'unsupported')]
    context = {'kind': 'container', 'target': 'current_root'}
    manager = Manager('cached')
    plan = resolve_plan(all_rows, manager, 'selected', context)
    assert plan['scope'] == 'container' and plan['action'] == 'review_only'
    assert [row['status'] for row in plan['items']] == [
        'provider_available', 'multiple_providers', 'no_provider_in_cached_metadata', 'unresolved', 'installed_provider_unusable']
    assert manager.queries == ['metadata', 'one', 'multiple', 'missing', 'unknown', 'broken']
    for state in ('expired', 'unavailable'):
        manager = Manager(state)
        plan = resolve_plan(all_rows, manager, 'selected', context)
        assert plan['items'][0]['status'] == ('repository_metadata_expired' if state == 'expired'
                                               else 'repository_metadata_unavailable')
        assert plan['items'][-1]['status'] == 'installed_provider_unusable'
        assert manager.queries == ['metadata']
    plan = resolve_plan(all_rows, None, 'ambiguous_managers', context)
    assert all(item['status'] == 'authority_unverified' for item in plan['items'])


def run_system_dependency_readiness_checks():
    with tempfile.TemporaryDirectory() as directory:
        fixture = prepared(directory)
        report = fixture.manager.diagnostics()
        root = Path(directory)
        query = Commands(root, lambda args: response(args, 'tool info\n'))
        result = capability_inventory(report, {}, query, tools('gcc', 'lsblk'), [], sys_root=root)
        states = {item['id']: item['status'] for item in result}
        assert states['python'] == 'satisfied' and states['compiler'] == 'satisfied'
        assert states['nvme'] == 'not_applicable' and states['nvidia-smi'] == 'not_applicable'
        devices = [{'render_node': '/dev/dri/renderD128', 'vendor_id': '10de'}]
        with patch('Modules.lvs_system_dependencies.os.access', return_value=False):
            write(root, 'renderD128')
            from Modules.lvs_system_dependencies import gpu_capabilities
            rows = list(gpu_capabilities(query, tools(), report['selected_interpreter'], devices, dev_drm=root))
        assert rows[0]['status'] == 'insufficient_privileges'
        assert all(item['status'] == 'satisfied' for item in rows[1:])
        # A large heterogeneous inventory keeps individual GPU access evidence.
        devices = [{'render_node': f'/dev/dri/renderD{128 + index}', 'vendor_id': vendor}
                   for index, vendor in enumerate(('10de', '1002', '8086') * 8)]
        for device in devices[:-1]:
            write(root, Path(device['render_node']).name)
        with patch('Modules.lvs_system_dependencies.os.access', side_effect=lambda path, _mode: path.name != 'renderD128'):
            access = next(gpu_capabilities(query, tools(), report['selected_interpreter'], devices, dev_drm=root))
        assert len(access['render_nodes']) == 24 and access['status'] == 'satisfied'
        assert access['render_nodes']['renderD128'] == 'insufficient_privileges'
        assert access['render_nodes']['renderD151'] == 'unavailable'
        positive = {'context': {'kind': 'container'}, 'managers': [], 'capabilities': [],
                    'proposed_plan': {'authority': 'selected', 'manager': 'apt-get', 'items': []}}
        fixture.output.clear()
        fixture.calls.clear()
        with patch('Modules.lvs_system_dependencies.inspect_system_dependencies', return_value=positive) as inspect:
            fixture.manager.ask = lambda _: '1'
            before = set(root.iterdir())
            fixture.manager.run_screen('System readiness', fixture.manager.system_readiness)
            assert set(root.iterdir()) == before
        assert inspect.call_count == 1
        assert 'System package provider: apt-get' in '\n'.join(fixture.output)
        assert 'proposed_plan' not in '\n'.join(fixture.output)
        assert 'Container (current root only)' in '\n'.join(readiness_lines(positive))
        assert not any('install' in args for args, _ in fixture.calls)
        # A complete no-manager inspection leaves no cache, lock, report, or child.
        with patch('Modules.lvs_system_dependencies.management_context',
                   return_value={'kind': 'ambiguous', 'target': 'current_root'}):
            before = set(root.iterdir())
            inspected = inspect_system_dependencies(report, tool=tools())
            assert inspected['proposed_plan']['authority'] == 'authority_unverified'
            assert set(root.iterdir()) == before


def run_system_query_budget_checks():
    with tempfile.TemporaryDirectory() as directory:
        scratch = Path(directory)
        query = QuerySession(scratch)
        checked = query.run([sys.executable, '-I', '-c', 'print("query")'])
        assert checked.returncode == 0 and checked.stdout.strip() == 'query'
        for program, timeout in (('import time; time.sleep(5)', 0.1), ('print("x"*300000)', 2)):
            try:
                query.run([sys.executable, '-I', '-c', program], timeout=timeout)
            except QueryUnavailable:
                pass
            else:
                raise AssertionError('Inspection command exceeded its limit')
        assert not list(scratch.iterdir())

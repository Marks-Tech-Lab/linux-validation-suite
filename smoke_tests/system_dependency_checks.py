"""Offline package database and readiness fixtures. No package operation is applied."""
from pathlib import Path
import json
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
            if 'repolist' in args or 'info' in args:
                from datetime import datetime, timezone
                now = datetime.now(timezone.utc)
                if 'repo' in args:
                    return response(args, 'Repo ID : fedora\nMetadata expire : 3600 seconds (last: {})\n'.format(now.strftime('%Y-%m-%d %H:%M:%S')))
                return response(args, 'Repo-id : baseos\nRepo-expire : 3600 second(s) (last: {})\n'.format(now.strftime('%a %b %d %H:%M:%S %Y')))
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
        assert manager.metadata() == 'unavailable'
        write(root, 'var/cache/zypp/solv/oss/cookie')
        write(root, 'var/cache/zypp/raw/oss/repodata/repomd.xml')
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


def run_system_package_installation_checks():
    from dataclasses import replace
    from Modules import lvs_system_package_installation as install
    from unittest.mock import Mock

    def item(name, priority, providers, status='provider_available', observed='missing', installed=()):
        return dict(capability=name, priority=priority, providers=list(providers), status=status,
                    observed=observed, installed_providers=list(installed))

    items = [item('compiler', 'recommended', ['gcc']), item('headers', 'required', ['gcc']),
             item('nvme', 'hardware-dependent', ['nvme-cli']), item('fio', 'optional', ['fio']),
             item('bad', 'required', ['bad'], observed='unusable'),
             item('many', 'required', ['a', 'b'], status='multiple_providers'),
             item('installed', 'required', ['old'], installed=['old']),
             item('unsafe', 'required', ['--assume-yes'])]
    plan = dict(authority='selected', scope='container', target='current_root', manager='apt-get',
                manager_path='/usr/bin/apt-get', metadata='cached', items=items)
    inspection = dict(context={'kind': 'container'}, proposed_plan=plan,
                      capabilities=[dict(id=item['capability'], label=item['capability']) for item in items])
    choices = install.package_choices(inspection)
    assert [(c.package, c.default) for c in choices] == [('gcc', True), ('nvme-cli', True), ('fio', False)]
    assert choices[0].capabilities == ('compiler', 'headers')
    for change in ({'authority': 'ambiguous_managers'}, {'scope': 'image_based'}, {'target': 'another_root'},
                   {'metadata': 'expired'}, {'metadata': 'unavailable'}):
        assert not install.package_choices(dict(inspection, proposed_plan=dict(plan, **change)))

    def simulation(name='gcc', version='12.1', *, code=0, removal=False):
        text = ('0 upgraded, 2 newly installed, {} to remove and 0 not upgraded.\n'.format(int(removal))
                + 'Inst libc6-dev (2.1 example [amd64])\n'
                + f'Inst {name} ({version} example [amd64])\n'
                + 'Conf libc6-dev (2.1 example [amd64])\n'
                + f'Conf {name} ({version} example [amd64])\n')
        return response([], text, code)

    manager = Mock(name='native-manager')
    manager.name, manager.path = 'apt-get', '/usr/bin/apt-get'
    manager.apt.side_effect = lambda *args, **kwargs: response(args, 'Package files:\n 500 repository\n') if args == ('policy',) else simulation()
    with tempfile.TemporaryDirectory() as directory, \
            patch.object(install, 'inspect_system_dependency_context', return_value=(inspection, manager)), \
            patch.object(install, 'executable_identity', return_value=(1, 2, 3, 4, 5)), \
            patch.object(install, 'current_root_identity', return_value=(1, 2, 3, 4)):
        manager.root = Path(directory)
        manager.query.deadline = time.monotonic() + 30
        metadata = write(manager.root, 'var/lib/apt/lists/fixture_InRelease', 'first revision')
        review = install.review_installation({}, {}, choices[:1], tool=tools('apt-get'))
        assert review.command[-2:] == ('install', 'gcc=12.1')
        assert len(review.changes) == 4 and 'libc6-dev' in review.transcript
        calls = manager.apt.call_args_list
        assert calls[1].args[-2:] == ('install', 'gcc') and '--simulate' in calls[1].args
        assert calls[2].args[-2:] == ('install', 'gcc=12.1') and '--simulate' in calls[2].args
        assert install.same_transaction(review, replace(review, transcript='different prose'))
        metadata.write_text('second revision')
        changed_policy = install.review_installation({}, {}, choices[:1], tool=tools('apt-get'))
        assert not install.same_transaction(review, changed_policy)
        runner = Mock(return_value=0)
        for candidate, approved in ((review, False), (replace(review, changes=('changed',)), True),
                                    (replace(review, repository_identity='changed'), True)):
            try:
                install.install_reviewed(review, candidate, approved=approved, tool=tools('apt-get'), run=runner)
            except install.InstallationUnavailable:
                pass
            else:
                raise AssertionError('Unreviewed transaction accepted')
        runner.assert_not_called()
        with patch.object(install.os, 'geteuid', return_value=1000):
            assert install.install_reviewed(review, review, approved=True,
                                            tool=tools('apt-get', 'sudo'), run=runner) == 0
        assert runner.call_args.args[0][:3] == ['/usr/bin/sudo', '--', '/usr/bin/apt-get']
        assert '--simulate' not in runner.call_args.args[0]
        assert '--no-remove' in runner.call_args.args[0] and '-y' not in runner.call_args.args[0]
        assert runner.call_args.kwargs['cwd'] == '/'
        for result in (simulation(removal=True), simulation(name='wrong'), simulation(code=100),
                       response([], '0 upgraded, 0 newly installed, 0 to remove and 0 not upgraded.')):
            manager.apt.side_effect = lambda *args, **kwargs: response(args, 'Package files:\n 500 repository\n') if args == ('policy',) else result
            try:
                install.review_installation({}, {}, choices[:1], tool=tools('apt-get'))
            except install.InstallationUnavailable:
                pass
            else:
                raise AssertionError('Invalid solver result accepted')


def run_system_package_setup_checks():
    from dataclasses import replace
    from Modules.lvs_environment_ui import EnvironmentScreens
    from Modules.lvs_system_package_installation import InstallationReview, package_choices
    from types import SimpleNamespace

    rows = [dict(id='compiler', label='Native C compiler', status='missing'),
            dict(id='fio', label='Optional fio', status='missing')]
    plan = dict(authority='selected', scope='mutable_native', target='current_root', manager='apt-get',
                manager_path='/usr/bin/apt-get', metadata='cached', items=[dict(capability='compiler', priority='recommended',
                observed='missing', status='provider_available', providers=['gcc'], installed_providers=[]),
                dict(capability='fio', priority='optional', observed='missing', status='provider_available',
                     providers=['fio'], installed_providers=[])])
    inspection = dict(context={'kind': 'mutable_native'}, proposed_plan=plan, capabilities=rows)
    choices = package_choices(inspection)
    review = InstallationReview('mutable_native', 'apt-get', '/usr/bin/apt-get', (1,), (2,), 'repositories',
                                choices[:1], ('Inst gcc',), ('/usr/bin/apt-get', 'install', 'gcc=1'), 'Native solver result')
    verified = dict(inspection, capabilities=[dict(rows[0], status='satisfied'), rows[1]])
    for answers, current, exit_status, expected_call in (
            (['', '2'], review, 0, False), (['', '1'], replace(review, changes=('changed',)), 0, False),
            (['', '1'], review, 1, True), (['', '1'], review, 0, True)):
        with tempfile.TemporaryDirectory() as directory:
            fixture = prepared(directory)
            prompts = iter(answers)
            fixture.manager.ask = lambda _: next(prompts)
            tty = SimpleNamespace(isatty=lambda: True)
            fixture.manager.screens = EnvironmentScreens(ask=fixture.manager.ask, output=fixture.output.append,
                                                          stdin=tty, stdout=tty)
            with patch.object(fixture.manager, 'thermal_readiness_details', return_value=({}, [])), \
                    patch.object(fixture.manager, 'guided_maintenance', return_value=['Python ready']) as local, \
                    patch('Modules.lvs_system_dependencies.inspect_system_dependencies', side_effect=[inspection, verified]), \
                    patch('Modules.lvs_system_package_installation.review_installation', side_effect=[review, current]) as preview, \
                    patch('Modules.lvs_system_package_installation.install_reviewed', return_value=exit_status) as native:
                result = fixture.manager.guided_setup()
                assert native.called == expected_call
                assert preview.call_args_list[0].args[2] == choices[:1]
                if expected_call:
                    assert native.call_args.kwargs['approved'] is True
                    assert any('Native C compiler: satisfied' in line for line in result)
                assert local.called == (expected_call and exit_status == 0)
                assert 'Native solver result' in '\n'.join(fixture.output)


def run_native_system_solver_checks():
    """Solver transcripts observed in network-disabled disposable distro containers."""
    from datetime import datetime, timedelta, timezone
    from unittest.mock import Mock
    from Modules import lvs_system_package_installation as install

    manager = Mock()
    manager.dnf_repository_policy.side_effect = lambda: PackageManager.dnf_repository_policy(manager)
    dnf_output = '''Package       Arch   Version        Repository      Size
Installing:
 stress-ng    x86_64 0.19.06-1.fc41 updates     16.6 MiB
Installing dependencies:
 Judy         x86_64 1.0.5-37.fc41  fedora     368.6 KiB

Transaction Summary:
 Installing:         2 packages
'''
    dnf_result = response([], dnf_output, 1, 'Updating and loading repositories:\nRepositories loaded.\nOperation aborted by the user.\n')
    manager.path = '/usr/bin/dnf5'
    manager.name = 'dnf5'
    manager.dnf.return_value = dnf_result
    changes, text, command = install.dnf5_preview(manager, ('stress-ng',))
    assert len(changes) == 2 and 'Installing dependencies: Judy' in changes[1]
    assert command[-1] == 'stress-ng-0.19.06-1.fc41.x86_64' and '--setopt=cacheonly=metadata' in command
    assert '--assumeno' in manager.dnf.call_args.args and '--assumeno' not in command
    for bad in (dnf_output.replace('Installing:         2 packages', 'Installing:         3 packages'),
                dnf_output.replace('Installing dependencies:', 'Removing:'),
                dnf_output.replace('Judy', 'stress-ng')):
        manager.dnf.return_value = response([], bad, 1, dnf_result.stderr)
        try:
            install.dnf5_preview(manager, ('stress-ng',))
        except install.InstallationUnavailable:
            pass
        else:
            raise AssertionError('Incomplete or broader DNF5 plan accepted')
    now = datetime.now(timezone.utc)
    for age in (1, 61):
        last = (now - timedelta(seconds=age)).strftime('%Y-%m-%d %H:%M:%S')
        manager.dnf.return_value = response([], f'Repo ID : fedora\nMetadata expire : 60 seconds (last: {last})\n')
        if age < 60:
            assert 'fedora' in install.repository_policy(manager, 'dnf5')
        else:
            try:
                install.repository_policy(manager, 'dnf5')
            except install.InstallationUnavailable:
                pass
            else:
                raise AssertionError('Expired DNF5 metadata accepted')

    with tempfile.TemporaryDirectory() as directory:
        manager.root = Path(directory)
        manager.path = str(write(manager.root, 'usr/bin/dnf4', '#!/usr/bin/python3\n'))
        manager.name = 'dnf4'
        manager.tool.side_effect = lambda name: name
        manager.query.scratch = manager.root / 'scratch'
        manager.copy_cache.return_value = manager.query.scratch / 'dnf4'
        native_archive = 'baseos-cache/packages/lsof-4.94.0-4.el9.x86_64.rpm'
        archive = write(manager.root, 'var/cache/dnf/' + native_archive, 'cached')
        transaction = dict(rows=[dict(install=True, name='lsof', arch='x86_64', version='4.94.0-4.el9',
                                      repository='baseos', archive=str(manager.copy_cache.return_value / native_archive),
                                      size=archive.stat().st_size)], installs=1, removes=0)
        manager.query.run.return_value = response([], json.dumps(transaction))
        changes, text, command = install.dnf4_preview(manager, ('lsof',))
        assert command[-1] == 'lsof-4.94.0-4.el9.x86_64' and '--cacheonly' in command
        assert install.DNF4_SOLVER in manager.query.run.call_args.args[0]
        archive.unlink()
        try:
            install.dnf4_preview(manager, ('lsof',))
        except install.InstallationUnavailable:
            pass
        else:
            raise AssertionError('Uncached DNF4 archive accepted')
        last = (datetime.now(timezone.utc) - timedelta(seconds=1)).strftime('%a %b %d %H:%M:%S %Y')
        manager.dnf.return_value = response([], f'cachedir: /tmp/private\nRepo-id : baseos\nRepo-expire : 60 second(s) (last: {last})\n',
                                           stderr='Last metadata expiration check: 0:00:01 ago.\n')
        assert 'cachedir:' not in install.repository_policy(manager, 'dnf4')

    xml = '''<stream><install-summary download-size="4465399" space-usage-diff="22569315" space-usage-removed="0" packages-to-change="2" need-restart="0" need-reboot="0">
<to-install><solvable type="package" name="libbsd0" edition="0.11.7-2.8" arch="x86_64" repository="repo-oss"/>
<solvable type="package" name="stress-ng" edition="0.19.06-1.1" arch="x86_64" repository="repo-oss"/></to-install>
</install-summary><fileconflict-summary><message type="warning">2 packages had to be excluded from file conflicts check because they are not yet downloaded.</message></fileconflict-summary></stream>'''
    manager.path = '/usr/bin/zypper'
    manager.zypp.return_value = response([], xml)
    changes, text, command = install.zypper_preview(manager, ('stress-ng',))
    assert len(changes) == 2 and 'not yet downloaded' in text
    assert command[-1] == 'stress-ng=0.19.06-1.1' and '--no-refresh' in command
    assert '--dry-run' in manager.zypp.call_args.args and '--dry-run' not in command
    for bad in (xml.replace('packages-to-change="2"', 'packages-to-change="3"'),
                xml.replace('<to-install>', '<to-remove><solvable name="old"/></to-remove><to-install>'),
                xml.replace('not yet downloaded', 'repository expired')):
        manager.zypp.return_value = response([], bad)
        try:
            install.zypper_preview(manager, ('stress-ng',))
        except install.InstallationUnavailable:
            pass
        else:
            raise AssertionError('Incomplete or broader Zypper plan accepted')

    manager.path = '/usr/bin/pacman'
    def pacman(*args, **kwargs):
        if args == ('-Qu',):
            return response([], code=1)
        if args == ('-Qq',):
            return response([], 'pacman\n')
        return response([], 'lksctp-tools 1.0.21-1 extra\nstress-ng 0.19.02-1 extra\n')
    manager.pacman.side_effect = pacman
    changes, text, command = install.pacman_preview(manager, ('stress-ng',))
    assert len(changes) == 2 and command[-1] == 'stress-ng=0.19.02-1'
    assert '--print' in manager.pacman.call_args.args and '--print' not in command
    assert '--confirm' in command and '--refresh' not in command
    manager.pacman.side_effect = lambda *args, **kwargs: response([], 'libfoo 1 -> 2\n') if args == ('-Qu',) else pacman(*args, **kwargs)
    try:
        install.pacman_preview(manager, ('stress-ng',))
    except install.InstallationUnavailable:
        pass
    else:
        raise AssertionError('Pacman partial-upgrade risk accepted')

    with tempfile.TemporaryDirectory() as directory:
        manager.root = Path(directory)
        manager.path = '/sbin/apk'
        archives = [write(manager.root, 'var/cache/apk/judy-1.0.5-r1.7efd88c4.apk', 'cached'),
                    write(manager.root, 'var/cache/apk/stress-ng-0.22.02-r0.1eba1d8e.apk', 'cached')]
        manager.apk.return_value = response([], 'The following NEW packages will be installed:\n judy stress-ng\n'
                                            '(1/2) Installing judy (1.0.5-r1)\n(2/2) Installing stress-ng (0.22.02-r0)\n'
                                            'OK: 242.9 MiB in 50 packages\n')
        changes, text, command = install.apk_preview(manager, ('stress-ng',))
        assert command[-1] == 'stress-ng=0.22.02-r0' and '--no-network' in command
        assert '--interactive' in command and '--simulate' not in command
        archives[0].unlink()
        try:
            install.apk_preview(manager, ('stress-ng',))
        except install.InstallationUnavailable:
            pass
        else:
            raise AssertionError('Uncached APK archive accepted')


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

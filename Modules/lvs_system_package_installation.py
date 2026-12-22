"""Reviewed system-package installation using native, non-mutating solver previews."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import time
from xml.etree import ElementTree

from .lvs_system_dependencies import inspect_system_dependency_context
from .lvs_system_package_managers import PACKAGE_NAME, QuerySession, SYSTEM_PATH, system_tool


class InstallationUnavailable(RuntimeError):
    """An installation cannot be safely reviewed from the available evidence."""


@dataclass(frozen=True)
class PackageChoice:
    package: str
    capabilities: tuple[str, ...]
    labels: tuple[str, ...]
    default: bool


@dataclass(frozen=True)
class InstallationReview:
    scope: str
    manager: str
    manager_path: str
    manager_identity: tuple[int, ...]
    root_identity: tuple[int, ...]
    repository_identity: str
    choices: tuple[PackageChoice, ...]
    changes: tuple[str, ...]
    command: tuple[str, ...]
    transcript: str


def package_choices(inspection):
    """Only unique, available providers of observed missing capabilities qualify."""
    plan = inspection['proposed_plan']
    if (plan['authority'] != 'selected' or plan['scope'] not in ('mutable_native', 'container')
            or plan['target'] != 'current_root' or plan['metadata'] != 'cached'):
        return ()
    capabilities = {row['id']: row for row in inspection['capabilities']}
    grouped = {}
    for item in plan['items']:
        providers = item['providers']
        if (item['status'] != 'provider_available' or item['observed'] != 'missing'
                or item['installed_providers'] or len(providers) != 1
                or not PACKAGE_NAME.fullmatch(providers[0])):
            continue
        grouped.setdefault(providers[0], []).append(item)
    return tuple(PackageChoice(package, tuple(item['capability'] for item in items),
                               tuple(capabilities[item['capability']]['label'] for item in items),
                               any(item['priority'] != 'optional' for item in items))
                 for package, items in grouped.items())


def unavailable_reason(inspection):
    plan = inspection['proposed_plan']
    if plan['authority'] == 'image_managed':
        return 'System packages are image-managed. Use the host image provisioning workflow.'
    if plan['authority'] != 'selected':
        return 'System package manager authority is unresolved. Review Check system readiness.'
    if plan['metadata'] in ('expired', 'unavailable'):
        return 'Repository metadata is expired or unavailable. Review the repositories with your system administrator before retrying.'
    if not installation_frontend(plan['manager'], plan['manager_path']):
        return f"Controlled installation for {plan['manager']} still requires native solver integration. Provider findings remain in Check system readiness."
    return 'No uniquely resolved missing system packages are available for installation.'


APT_OPTIONS = ('--no-remove', '--no-install-recommends',
               '-o', 'APT::Get::Assume-Yes=false', '-o', 'APT::Get::Assume-No=false')
APT_ROOT = ('-o', 'Dir=/', '-o', 'Dir::State::status=/var/lib/dpkg/status')
APT_CHANGE = re.compile(r'^(Inst|Conf) (\S+) (?:\[[^\]]+\] )?\((\S+)(?: [^\n]*)?\)$')
APT_SUMMARY = re.compile(r'^(\d+) upgraded, (\d+) newly installed, (\d+) to remove and \d+ not upgraded\.$', re.M)
DNF5_ROOT = ('--installroot=/', '--setopt=cacheonly=metadata', '--setopt=*.skip_if_unavailable=False')
DNF_OPTIONS = ('--setopt=install_weak_deps=False',
                '--setopt=assumeyes=False', '--setopt=assumeno=False')
DNF4_ROOT = ('--installroot=/', '--cacheonly', '--setopt=*.skip_if_unavailable=False')
ZYPPER_ROOT = ('--root', '/', '--no-refresh')
ZYPPER_OPTIONS = ('--no-recommends', '--details')
PACMAN_ROOT = ('--root', '/', '--dbpath', '/var/lib/pacman')
PACMAN_OPTIONS = ('--sync', '--needed', '--confirm')
APK_ROOT = ('--root', '/', '--no-network')
APK_OPTIONS = ('add', '--interactive')


def installation_frontend(name, path):
    if name in ('apt-get', 'dnf4', 'dnf5', 'zypper', 'pacman', 'apk'):
        return name
    if name == 'dnf' and path:
        return 'dnf5' if Path(path).resolve().name == 'dnf5' else 'dnf4'
    return None


def apt_simulation(manager, arguments):
    result = manager.apt(*APT_OPTIONS, '--simulate', 'install', *arguments, utility='apt-get', timeout=30)
    text = result.stdout.strip()
    summary = APT_SUMMARY.search(text)
    if (result.returncode or result.stderr.strip() or summary is None
            or int(summary[3]) or re.search(r'^(Remv|Purg) ', text, re.M)):
        raise InstallationUnavailable('APT could not produce a complete, removal-free solver preview.\n' + text + '\n' + result.stderr)
    installs, configures, changes = {}, {}, []
    for line in text.splitlines():
        if not line.startswith(('Inst ', 'Conf ')):
            continue
        match = APT_CHANGE.fullmatch(line)
        if not match:
            raise InstallationUnavailable('APT returned an unrecognized package change: ' + line)
        target, name, version = match.groups()
        records = installs if target == 'Inst' else configures
        if name in records:
            raise InstallationUnavailable('APT returned duplicate package changes.')
        records[name] = version
        changes.append(line)
    if (len(installs) != int(summary[1]) + int(summary[2]) or installs != configures
            or not installs):
        raise InstallationUnavailable('APT preview does not reconcile the complete install/configure transaction.')
    return installs, tuple(changes), text


def apt_preview(manager, packages):
    installs, changes, _ = apt_simulation(manager, packages)
    versions = {}
    for name, version in installs.items():
        package = name.split(':', 1)[0]
        if package in packages:
            if package in versions:
                raise InstallationUnavailable('APT resolved multiple architectures for a selected package.')
            versions[package] = version
    if set(versions) != set(packages):
        raise InstallationUnavailable('APT did not resolve every selected provider to an installation.')
    # Pin explicitly requested packages to the reviewed versions. Dependencies
    # remain dependencies rather than becoming manually installed packages.
    pinned = tuple(f'{package}={versions[package]}' for package in packages)
    _, pinned_changes, text = apt_simulation(manager, pinned)
    if sorted(changes) != sorted(pinned_changes):
        raise InstallationUnavailable('APT resolved different dependency changes when package versions were pinned.')
    return pinned_changes, text, (manager.path, *APT_ROOT, *APT_OPTIONS, 'install', *pinned)


def dnf5_simulation(manager, arguments):
    result = manager.dnf(*DNF_OPTIONS, '--assumeno', 'install', *arguments, cache=True, quiet=False, timeout=30)
    text = result.stdout.strip() + '\n' + result.stderr.strip()
    if (result.returncode != 1 or 'Operation aborted by the user.' not in text
            or re.search(r'^(?:Error|Warning):', text, re.M)):
        raise InstallationUnavailable('DNF5 could not produce a complete dry transaction.\n' + text)
    # DNF5 reports a transaction table and then a separate count. Reject
    # unresolved, replacement, removal or upgrade effects until they can be
    # reconciled with the installed versions and reviewed individually.
    table, separator, summary = result.stdout.partition('Transaction Summary:')
    count = re.fullmatch(r'\s*Installing:\s+(\d+) packages?\s*', summary)
    if not separator or not count:
        raise InstallationUnavailable('DNF5 proposed additional or unresolved transaction effects.\n' + text)
    installs = {}
    changes = []
    section = None
    for line in table.splitlines():
        line = line.strip()
        if not line or line.startswith('Package '):
            continue
        if line in ('Installing:', 'Installing dependencies:'):
            section = line
            continue
        fields = line.split()
        if section is None or len(fields) != 6 or not all(PACKAGE_NAME.fullmatch(value) for value in (fields[0], fields[1], fields[3])):
            raise InstallationUnavailable('DNF5 returned an unrecognized transaction row.\n' + text)
        name, arch, version, repository, _, _ = fields
        if name in installs:
            raise InstallationUnavailable('DNF5 resolved multiple versions or architectures for a package.')
        installs[name] = f'{version}.{arch}'
        changes.append(f'{section} {name} {version}.{arch} ({repository})')
    if len(installs) != int(count[1]) or not installs:
        raise InstallationUnavailable('DNF5 transaction rows do not reconcile with the solver summary.')
    return installs, tuple(changes), text


def dnf5_preview(manager, packages):
    installs, changes, _ = dnf5_simulation(manager, packages)
    if not set(packages) <= installs.keys():
        raise InstallationUnavailable('DNF5 did not resolve every selected provider to an installation.')
    pinned = tuple(f'{package}-{installs[package]}' for package in packages)
    _, pinned_changes, text = dnf5_simulation(manager, pinned)
    if sorted(changes) != sorted(pinned_changes):
        raise InstallationUnavailable('DNF5 resolved different dependency changes when package versions were pinned.')
    return pinned_changes, text, (manager.path, *DNF5_ROOT, *DNF_OPTIONS, 'install', *pinned)


# DNF4's CLI requires root even for --assumeno. Use the native system library's
# cache-only solver instead of elevating before the transaction is reviewed.
DNF4_SOLVER = '''import dnf, dnf.rpm, dnf.transaction, json, sys
from pathlib import Path
scratch, cache, *packages = sys.argv[1:]
with dnf.Base() as base:
    conf = base.conf
    conf.read()
    conf.installroot = '/'
    conf.cachedir = cache
    conf.persistdir = str(Path(scratch) / 'persist')
    conf.logdir = scratch
    conf.cacheonly = True
    conf.plugins = False
    conf.install_weak_deps = False
    conf.substitutions.update_from_etc('/', varsdir=conf.varsdir)
    release, major, minor = dnf.rpm.detect_releasevers('/')
    if not release:
        raise ValueError('Native release version unavailable')
    conf.releasever = release
    if major is not None:
        conf.releasever_major = major
    if minor is not None:
        conf.releasever_minor = minor
    base.read_all_repos()
    for repo in base.repos.iter_enabled():
        repo.skip_if_unavailable = False
    base.fill_sack_from_repos_in_cache(load_system_repo=True)
    for package in packages:
        base.install(package, strict=True)
    base.resolve(allow_erasing=False)
    rows = []
    for item in base.transaction:
        pkg = item.pkg
        rows.append(dict(install=item.action == dnf.transaction.PKG_INSTALL, name=pkg.name,
                         arch=pkg.arch, version=pkg.evr, repository=pkg.reponame,
                         archive=pkg.localPkg(), size=pkg.downloadsize))
    print(json.dumps(dict(rows=rows, installs=len(base.transaction.install_set),
                          removes=len(base.transaction.remove_set))))
'''


def dnf4_simulation(manager, arguments):
    with Path(manager.path).open('rb') as stream:
        shebang = stream.readline(1024).decode(errors='replace').strip()
    interpreter = shebang[2:].split()[0] if shebang.startswith('#!') and shebang[2:].split() else ''
    if not interpreter.startswith('/') or 'python' not in Path(interpreter).name or not manager.tool(interpreter):
        raise InstallationUnavailable('DNF4 native Python interpreter could not be verified.')
    source = manager.root / 'var/cache/dnf'
    cache = manager.copy_cache(source)
    (manager.query.scratch / 'persist').mkdir(parents=True, exist_ok=True)
    result = manager.query.run([interpreter, '-I', '-B', '-c', DNF4_SOLVER, str(manager.query.scratch),
                                str(cache), *arguments], timeout=30)
    if result.returncode or result.stderr.strip():
        raise InstallationUnavailable('DNF4 native cache-only solver could not complete.\n' + result.stdout + result.stderr)
    try:
        transaction = json.loads(result.stdout)
        rows = transaction['rows']
        if transaction['removes'] or len(rows) != transaction['installs'] or not rows:
            raise ValueError('Additional or incomplete transaction effects')
        installs = {}
        changes = []
        for row in rows:
            name, arch, version, repository = (row[k] for k in ('name', 'arch', 'version', 'repository'))
            if (not row['install'] or name in installs
                    or not all(PACKAGE_NAME.fullmatch(value) for value in (name, arch, repository))):
                raise ValueError('Unrecognized or duplicate package change')
            relative = Path(row['archive']).relative_to(cache)
            archive = source / relative
            if ('..' in relative.parts or not archive.is_file() or archive.stat().st_size != row['size']):
                raise ValueError(f'Package archive for {name} {version} is not cached. Prepare it with the administrator before retrying.')
            installs[name] = f'{version}.{arch}'
            changes.append(f'Install {name} {version}.{arch} ({repository})')
    except (KeyError, TypeError, ValueError, OSError) as error:
        raise InstallationUnavailable(f'DNF4 transaction cannot be verified: {error}') from error
    return installs, tuple(changes), '\n'.join(changes)


def dnf4_preview(manager, packages):
    installs, changes, _ = dnf4_simulation(manager, packages)
    if not set(packages) <= installs.keys():
        raise InstallationUnavailable('DNF4 did not resolve every selected provider to an installation.')
    pinned = tuple(f'{package}-{installs[package]}' for package in packages)
    _, pinned_changes, text = dnf4_simulation(manager, pinned)
    if sorted(changes) != sorted(pinned_changes):
        raise InstallationUnavailable('DNF4 resolved different dependency changes when package versions were pinned.')
    return pinned_changes, text, (manager.path, *DNF4_ROOT, *DNF_OPTIONS, 'install', *pinned)


def zypper_simulation(manager, arguments):
    result = manager.zypp('install', '--dry-run', *ZYPPER_OPTIONS, *arguments, timeout=30)
    if result.returncode or result.stderr.strip():
        raise InstallationUnavailable('Zypper could not produce a complete solver preview.\n' + result.stdout + result.stderr)
    try:
        root = ElementTree.fromstring(result.stdout)
        summaries = root.findall('install-summary')
        if len(summaries) != 1 or root.findall('.//message[@type="error"]'):
            raise ValueError('Missing or ambiguous transaction summary')
        summary = summaries[0]
        if any(child.tag != 'to-install' and len(child) for child in summary):
            raise ValueError('Additional transaction effects need separate review')
        if int(summary.get('space-usage-removed', '-1')) != 0:
            raise ValueError('Unreconciled removal effects')
        installs = {}
        changes = []
        for row in summary.findall('to-install/solvable'):
            name, version, arch, repository = (row.attrib[k] for k in ('name', 'edition', 'arch', 'repository'))
            if (row.get('type') != 'package' or name in installs
                    or not all(PACKAGE_NAME.fullmatch(value) for value in (name, arch, repository))):
                raise ValueError('Unrecognized or duplicate package row')
            installs[name] = version
            changes.append(f'Install {name} {version}.{arch} ({repository})')
        if not installs or len(installs) != int(summary.attrib['packages-to-change']):
            raise ValueError('Package change count does not reconcile')
    except (ElementTree.ParseError, ValueError, TypeError, KeyError) as error:
        raise InstallationUnavailable(f'Zypper solver evidence is incomplete: {error}.\n{result.stdout}') from error
    # The XML preview can report that file conflicts need package downloads.
    # Show those warnings rather than claiming this checked file conflicts.
    notes = [message.text or '' for message in root.findall('.//message[@type="warning"]')]
    if any(re.search(r'out[- ]of[- ]date|expired|cannot load', note, re.I) for note in notes):
        raise InstallationUnavailable('Zypper repository metadata needs administrator refresh.\n' + '\n'.join(notes))
    details = changes + [f'Download: {summary.get("download-size", "unknown")} bytes',
                         f'Additional space: {summary.get("space-usage-diff", "unknown")} bytes',
                         f'Restart required: {summary.get("need-restart", "unknown")}',
                         f'Reboot required: {summary.get("need-reboot", "unknown")}'] + notes
    return installs, tuple(changes), '\n'.join(details)


def zypper_preview(manager, packages):
    installs, changes, _ = zypper_simulation(manager, packages)
    if not set(packages) <= installs.keys():
        raise InstallationUnavailable('Zypper did not resolve every selected provider to an installation.')
    pinned = tuple(f'{package}={installs[package]}' for package in packages)
    _, pinned_changes, text = zypper_simulation(manager, pinned)
    if sorted(changes) != sorted(pinned_changes):
        raise InstallationUnavailable('Zypper resolved different dependency changes when package versions were pinned.')
    return pinned_changes, text, (manager.path, *ZYPPER_ROOT, 'install', *ZYPPER_OPTIONS, *pinned)


def pacman_simulation(manager, arguments):
    upgrades = manager.pacman('-Qu', timeout=30)
    if upgrades.returncode not in (0, 1) or upgrades.stderr.strip() or upgrades.stdout.strip():
        raise InstallationUnavailable('Pacman reports pending upgrades or unresolved package state. Complete the system upgrade before reviewing LVS dependencies.\n' + upgrades.stdout + upgrades.stderr)
    installed = manager.pacman('-Qq')
    if installed.returncode or installed.stderr.strip():
        raise InstallationUnavailable('Pacman installed package inventory could not be verified.')
    result = manager.pacman(*PACMAN_OPTIONS, '--print', '--print-format', '%n %v %r', *arguments, timeout=30)
    if result.returncode or result.stderr.strip():
        raise InstallationUnavailable('Pacman could not produce a complete solver preview.\n' + result.stdout + result.stderr)
    packages = {}
    changes = []
    for line in result.stdout.splitlines():
        fields = line.split()
        if len(fields) != 3 or not all(PACKAGE_NAME.fullmatch(value) for value in (fields[0], fields[2])):
            raise InstallationUnavailable('Pacman returned an unrecognized transaction row: ' + line)
        name, version, repository = fields
        if name in packages:
            raise InstallationUnavailable('Pacman returned duplicate package changes.')
        packages[name] = version
        changes.append(f'Install {name} {version} ({repository})')
    if not packages or set(packages) & set(installed.stdout.splitlines()):
        raise InstallationUnavailable('Pacman proposed changes to installed packages. Complete the system upgrade separately.')
    return packages, tuple(changes), '\n'.join(changes)


def pacman_preview(manager, packages):
    installs, changes, _ = pacman_simulation(manager, packages)
    if not set(packages) <= installs.keys():
        raise InstallationUnavailable('Pacman did not resolve every selected provider to an installation.')
    pinned = tuple(f'{package}={installs[package]}' for package in packages)
    _, pinned_changes, text = pacman_simulation(manager, pinned)
    if sorted(changes) != sorted(pinned_changes):
        raise InstallationUnavailable('Pacman resolved different dependency changes when package versions were pinned.')
    return pinned_changes, text, (manager.path, *PACMAN_ROOT, *PACMAN_OPTIONS, *pinned)


def apk_simulation(manager, arguments):
    result = manager.apk(*APK_OPTIONS, '--simulate', *arguments, timeout=30)
    if result.returncode or result.stderr.strip() or not re.search(r'^OK:', result.stdout, re.M):
        raise InstallationUnavailable('APK could not produce a complete cache-only preview. The administrator may need to prepare the package archives first.\n' + result.stdout + result.stderr)
    installs = {}
    changes = []
    expected = None
    for line in result.stdout.splitlines():
        if not re.match(r'^\(\d+/\d+\)', line):
            continue
        match = re.fullmatch(r'\((\d+)/(\d+)\) Installing (\S+) \((\S+)\)', line)
        if not match:
            raise InstallationUnavailable('APK proposed changes beyond new package installations.\n' + result.stdout)
        number, total, name, version = match.groups()
        if (int(number) != len(changes) + 1 or (expected is not None and expected != int(total))
                or not PACKAGE_NAME.fullmatch(name) or name in installs):
            raise InstallationUnavailable('APK solver change count or package identity is inconsistent.')
        expected = int(total)
        installs[name] = version
        changes.append(f'Install {name} {version}')
    if not installs or len(installs) != expected:
        raise InstallationUnavailable('APK transaction rows do not reconcile with its solver summary.')
    # Older APK versions may simulate a transaction without proving that its
    # archives are cached. Never fall back to a network-enabled install.
    caches = [manager.root / 'etc/apk/cache', manager.root / 'var/cache/apk']
    for name, version in installs.items():
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9+_.:~\-]*', version):
            raise InstallationUnavailable('APK reported an unrecognized package version.')
        archive = f'{name}-{version}'
        if not any(path.is_file() and path.stat().st_size > 0
                   for cache in caches for pattern in (archive + '.apk', archive + '.*.apk')
                   for path in cache.glob(pattern)):
            raise InstallationUnavailable(f'APK archive for {name} {version} is not cached. Prepare it with the administrator before retrying.')
    return installs, tuple(changes), result.stdout.strip()


def apk_preview(manager, packages):
    installs, changes, _ = apk_simulation(manager, packages)
    if not set(packages) <= installs.keys():
        raise InstallationUnavailable('APK did not resolve every selected provider to an installation.')
    pinned = tuple(f'{package}={installs[package]}' for package in packages)
    _, pinned_changes, text = apk_simulation(manager, pinned)
    if sorted(changes) != sorted(pinned_changes):
        raise InstallationUnavailable('APK resolved different dependency changes when package versions were pinned.')
    return pinned_changes, text, (manager.path, *APK_ROOT, *APK_OPTIONS, *pinned)


def metadata_file_digest(path, deadline):
    digest = hashlib.sha256()
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), 'rb') as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise InstallationUnavailable(f'Repository metadata is not a regular file: {path.name}')
        while chunk := stream.read(65536):
            if time.monotonic() >= deadline:
                raise InstallationUnavailable('Repository metadata verification exceeded the inspection budget.')
            digest.update(chunk)
        after = path.stat()
    if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
            after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
        raise InstallationUnavailable('Repository metadata changed during verification.')
    return digest.hexdigest()


def cached_metadata_identity(manager, frontend):
    if frontend == 'apt-get':
        root = manager.root / 'var/lib/apt/lists'
        files = sorted(path for pattern in ('*_InRelease', '*_Release') for path in root.glob(pattern))
    elif frontend == 'pacman':
        root = manager.root / 'var/lib/pacman/sync'
        files = [root / f'{alias}.db' for alias in manager.repo_aliases]
    elif frontend == 'zypper':
        root = manager.root / 'var/cache/zypp'
        files = []
        for alias in manager.repo_aliases:
            raw = root / 'raw' / alias
            manifests = [raw / name for name in ('repodata/repomd.xml', 'content', 'directory.yast') if (raw / name).is_file()]
            if not manifests:
                raise InstallationUnavailable('Zypper raw repository metadata is unavailable.')
            files.extend([*manifests, root / 'solv' / alias / 'cookie'])
    else:
        return ''
    signatures = []
    for path in files:
        relative = path.relative_to(root)
        digest = metadata_file_digest(path, manager.query.deadline)
        if frontend == 'zypper' and manager.cache is not None:
            if metadata_file_digest(manager.cache / relative, manager.query.deadline) != digest:
                raise InstallationUnavailable('Zypper copied repository metadata differs from the cached root metadata.')
        signatures.append(f'{relative} {digest}')
    return '\n'.join(signatures)


def repository_policy(manager, frontend):
    if frontend == 'apt-get':
        result = manager.apt('policy')
    elif frontend in ('dnf4', 'dnf5'):
        state, policy = manager.dnf_repository_policy()
        if state != 'cached':
            raise InstallationUnavailable(f'{frontend}: {policy}. Have the administrator verify or refresh repositories and reopen setup.')
        return policy
    elif frontend == 'zypper':
        if manager.zypp_has_services():
            raise InstallationUnavailable('Zypper repository services require separate administrator review before controlled installation.')
        result = manager.zypp('repos', '--details', cache=False)
    elif frontend == 'apk':
        result = manager.apk('version', '-I')
    else:
        result = manager.run_other('pacman-conf')
    if result.returncode or result.stderr.strip() or not result.stdout.strip():
        raise InstallationUnavailable(f'{frontend} repository policy could not be verified.')
    return result.stdout + '\n' + cached_metadata_identity(manager, frontend)


def executable_identity(path):
    info = Path(path).stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def current_root_identity():
    root, namespace = Path('/').stat(), Path('/proc/self/ns/mnt').stat()
    return root.st_dev, root.st_ino, namespace.st_dev, namespace.st_ino


def review_installation(report, thermal, selected, *, tool=system_tool):
    """Resolve providers again and obtain a native preview in disposable scratch."""
    if not selected or len({choice.package for choice in selected}) != len(selected):
        raise InstallationUnavailable('Select distinct resolved packages for review.')
    with tempfile.TemporaryDirectory(prefix='lvs-system-install-review-') as directory:
        query = QuerySession(Path(directory), seconds=90)
        inspection, manager = inspect_system_dependency_context(report, thermal, query, tool)
        available = {choice.package: choice for choice in package_choices(inspection)}
        if any(available.get(choice.package) != choice for choice in selected):
            raise InstallationUnavailable('System package providers or requirements changed. Review the updated readiness findings.')
        frontend = installation_frontend(manager.name, manager.path) if manager else None
        if frontend is None:
            raise InstallationUnavailable(unavailable_reason(inspection))
        if tool(manager.name) != manager.path:
            raise InstallationUnavailable('System package manager identity changed during inspection.')
        root_identity = current_root_identity()
        identity = executable_identity(manager.path)
        policy = repository_policy(manager, frontend)
        repositories = hashlib.sha256(policy.encode()).hexdigest()
        previews = {'apt-get': apt_preview, 'dnf4': dnf4_preview, 'dnf5': dnf5_preview, 'zypper': zypper_preview,
                    'pacman': pacman_preview, 'apk': apk_preview}
        changes, transcript, command = previews[frontend](manager, tuple(choice.package for choice in selected))
        after_policy = repository_policy(manager, frontend)
        if (after_policy != policy
                or current_root_identity() != root_identity or executable_identity(manager.path) != identity):
            raise InstallationUnavailable('System package environment changed during the solver preview.')
        return InstallationReview(inspection['context']['kind'], manager.name, manager.path, identity,
                                  root_identity, repositories, tuple(selected), changes, command, transcript)


def same_transaction(previous, current):
    # Include the actual versioned solver changes; diagnostic prose can vary.
    return (previous.scope, previous.manager, previous.manager_path, previous.manager_identity,
            previous.root_identity, previous.repository_identity, previous.choices, sorted(previous.changes), previous.command) == (
                current.scope, current.manager, current.manager_path, current.manager_identity,
                current.root_identity, current.repository_identity, current.choices, sorted(current.changes), current.command)


def native_install_command(command, *, cwd, env):
    with subprocess.Popen(command, cwd=cwd, env=env) as process:
        try:
            return process.wait()
        except KeyboardInterrupt:
            # The terminal also delivers the interrupt to the installer. Wait
            # for its own cancellation/transaction handling to finish.
            return process.wait()


def install_reviewed(review, revalidated, *, approved, tool=system_tool, run=native_install_command):
    """Invoke the native interactive installer after the caller's explicit review.

    The caller must prepare a fresh solver review after confirmation.
    The package manager retains its own native transaction confirmation and locks.
    """
    if approved is not True or not same_transaction(review, revalidated):
        raise InstallationUnavailable('The package transaction needs a fresh affirmative review.')
    frontend = installation_frontend(review.manager, review.manager_path)
    prefixes = {'apt-get': (*APT_ROOT, *APT_OPTIONS, 'install'),
                'dnf4': (*DNF4_ROOT, *DNF_OPTIONS, 'install'),
                'dnf5': (*DNF5_ROOT, *DNF_OPTIONS, 'install'),
                'zypper': (*ZYPPER_ROOT, 'install', *ZYPPER_OPTIONS),
                'pacman': (*PACMAN_ROOT, *PACMAN_OPTIONS), 'apk': (*APK_ROOT, *APK_OPTIONS)}
    if frontend not in prefixes:
        raise InstallationUnavailable('The package frontend has no supported installation path.')
    prefix = (review.manager_path, *prefixes[frontend])
    pinned = review.command[len(prefix):]
    separator = '-' if frontend in ('dnf4', 'dnf5') else '='
    if (review.command[:len(prefix)] != prefix
            or len(pinned) != len(review.choices)
            or any(not PACKAGE_NAME.fullmatch(choice.package)
                   or not pin.startswith(choice.package + separator)
                   or not pin[len(choice.package) + 1:]
                   or any(character.isspace() for character in pin)
                   for pin, choice in zip(pinned, review.choices))):
        raise InstallationUnavailable('The reviewed command does not match a supported package transaction.')
    if (tool(review.manager) != review.manager_path
            or executable_identity(review.manager_path) != review.manager_identity
            or current_root_identity() != review.root_identity):
        raise InstallationUnavailable('System package environment changed before installation.')
    command = list(review.command)
    if os.geteuid():
        sudo = tool('sudo')
        if not sudo:
            raise InstallationUnavailable('Trusted sudo is unavailable. Ask your system administrator to install the reviewed packages.')
        command = [sudo, '--', *command]
    # Inherit the controlling terminal for sudo and native confirmation; unlike
    # LVS-owned Python installers, never forcibly terminate a system transaction.
    env = {'PATH': SYSTEM_PATH, 'LC_ALL': 'C', 'TERM': os.environ.get('TERM', 'dumb')}
    return run(command, cwd='/', env=env)

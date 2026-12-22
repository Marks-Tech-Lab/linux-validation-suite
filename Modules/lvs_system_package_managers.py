"""Bounded queries against installed-system databases and existing repository metadata."""
from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import signal
import subprocess
import time
from xml.etree import ElementTree

SYSTEM_PATH = '/usr/sbin:/usr/bin:/sbin:/bin'
MANAGERS = ('apt-get', 'dnf5', 'dnf4', 'dnf', 'pacman', 'zypper', 'apk', 'rpm-ostree', 'bootc', 'ostree')
IMAGE_MANAGERS = ('rpm-ostree', 'bootc', 'ostree')
PACKAGE_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9+_.-]*\Z')


class QueryUnavailable(RuntimeError):
    pass


def system_tool(name: str) -> str | None:
    """Use OS-managed programs, preserving argv[0] for multicall executables."""
    found = shutil.which(name, path=SYSTEM_PATH)
    if not found:
        return None
    try:
        target = Path(found).resolve(strict=True)
        for entry in (target, *target.parents):
            info = entry.stat()
            if info.st_uid != 0 or info.st_mode & 0o022:
                return None
        return found
    except (OSError, RuntimeError):
        return None


def read_file(path: Path, limit: int = 131072) -> str:
    try:
        with path.open('rb') as stream:
            return stream.read(limit).decode('utf-8', errors='replace')
    except OSError:
        return ''


class QuerySession:
    """All writable scratch is temporary. Commands share a total time budget."""
    def __init__(self, scratch: Path, seconds: float = 20):
        self.scratch = scratch
        self.deadline = time.monotonic() + seconds
        self.env = {'PATH': SYSTEM_PATH, 'LC_ALL': 'C', 'TZ': 'UTC', 'HOME': str(scratch),
                    'XDG_CACHE_HOME': str(scratch), 'XDG_CONFIG_HOME': str(scratch),
                    'XDG_STATE_HOME': str(scratch), 'TMPDIR': str(scratch),
                    'ZYPP_LOGFILE': str(scratch / 'zypp.log'), 'ZYPP_LOCKFILE_ROOT': str(scratch),
                    'ZYPP_READONLY_HACK': '1', 'PYTHONDONTWRITEBYTECODE': '1'}

    def run(self, args, *, timeout=4, **_kwargs) -> subprocess.CompletedProcess:
        deadline = min(self.deadline, time.monotonic() + timeout)
        if deadline <= time.monotonic():
            raise QueryUnavailable('Inspection time budget reached')
        streams = [bytearray(), bytearray()]
        try:
            with subprocess.Popen(args, cwd=self.scratch, env=self.env, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True) as process:
                try:
                    with selectors.DefaultSelector() as selector:
                        selector.register(process.stdout, selectors.EVENT_READ, streams[0])
                        selector.register(process.stderr, selectors.EVENT_READ, streams[1])
                        while selector.get_map():
                            remaining = deadline - time.monotonic()
                            if remaining <= 0:
                                raise QueryUnavailable('Query timed out')
                            for key, _ in selector.select(remaining):
                                chunk = os.read(key.fd, 16384)
                                if not chunk:
                                    selector.unregister(key.fileobj)
                                key.data.extend(chunk)
                                if len(key.data) > 262144:
                                    raise QueryUnavailable('Query output limit reached')
                    status = process.wait(timeout=max(0, deadline - time.monotonic()))
                except BaseException:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    raise
        except (OSError, subprocess.TimeoutExpired) as error:
            raise QueryUnavailable(str(error)) from error
        return subprocess.CompletedProcess(args, status, *[s.decode(errors='replace') for s in streams])


def management_context(query: QuerySession, root: Path = Path('/'), tool=system_tool) -> dict:
    """Observe the current root only. Never use host namespaces from a container."""
    def read(name):
        return read_file(root / name)

    def result(kind, evidence):
        return {'kind': kind, 'evidence': evidence, 'target': 'current_root'}

    markers = [name for name in ('.dockerenv', 'run/.containerenv', 'run/systemd/container')
               if (root / name).exists()]
    if not markers and re.search(r'/(docker|kubepods|lxc|libpod)[/-]', read('proc/1/cgroup')):
        markers.append('PID 1 cgroup')
    if markers:
        return result('container', markers)
    detect = tool('systemd-detect-virt')
    if detect:
        try:
            if query.run([detect, '--container']).returncode == 0:
                return result('container', ['systemd container detection'])
            if query.run([detect, '--chroot']).returncode == 0:
                return result('ambiguous', ['chroot detected'])
        except QueryUnavailable:
            pass
    try:
        current_root = root.stat()
        init_root = (root / 'proc/1/root').stat()
        if (current_root.st_dev, current_root.st_ino) != (init_root.st_dev, init_root.st_ino):
            return result('ambiguous', ['current root differs from PID 1 root'])
    except OSError:
        pass  # An unprivileged user often cannot stat /proc/1/root.
    if (root / 'run/ostree-booted').exists():
        return result('image_based', ['/run/ostree-booted'])
    mounts = {}
    for line in read('proc/self/mountinfo').splitlines():
        before, sep, after = line.partition(' - ')
        fields = before.split()
        if sep and len(fields) >= 6 and fields[4] in ('/', '/usr'):
            mounts[fields[4]] = (set(fields[5].split(',')), after.split()[0] if after else '', fields[3])
    system_root = mounts.get('/')
    usr = mounts.get('/usr', system_root)
    if system_root and usr and 'ro' in usr[0]:
        return result('ambiguous', ['system filesystem mounted read-only'])
    if (system_root and usr and 'rw' in usr[0] and system_root[1] not in ('overlay', 'aufs', 'tmpfs', 'rootfs')
            and (system_root[2] == '/' or system_root[1] == 'btrfs')
            and read('proc/1/comm').strip() in ('systemd', 'init', 'openrc-init', 'runit', 's6-svscan')):
        return result('mutable_native', ['native PID 1 and writable system mount'])
    return result('ambiguous', ['native or container authority could not be verified'])


class PackageManager:
    def __init__(self, name, path, query, tool, root=Path('/')):
        self.name, self.path, self.query, self.tool, self.root = name, path, query, tool, root
        self.family = 'dnf' if name.startswith('dnf') else name
        self.cache = None
        self.repo_aliases = ()
        self.apk_major = None

    def call(self, *args, path=None, timeout=4):
        return self.query.run([path or self.path, *args], timeout=timeout)

    def run_other(self, tool, *args, timeout=4):
        path = self.tool(tool)
        if not path:
            raise QueryUnavailable('Required query utility unavailable: ' + tool)
        return self.call(*args, path=path, timeout=timeout)

    def apt(self, *args, utility='apt-cache', timeout=4):
        return self.run_other(utility, '-o', 'Dir=/', '-o', 'Dir::State::status=/var/lib/dpkg/status',
                              '-o', 'Dir::Cache::pkgcache=', '-o', 'Dir::Cache::srcpkgcache=', *args, timeout=timeout)

    def rpm(self, *args):
        # RPM 4/6 query mode opens the installed database without creating it.
        return self.run_other('rpm', '--root', '/', *args)

    def owns(self, filename):
        if self.family == 'apt-get':
            result = self.run_other('dpkg-query', '--admindir=/var/lib/dpkg', '-S', filename)
        elif self.family in ('dnf', 'zypper'):
            result = self.rpm('-qf', '--qf', '%{NAME}\n', filename)
        elif self.family == 'pacman':
            result = self.pacman('-Qoq', filename)
        else:
            result = self.apk('info', '--who-owns', filename)
        return result.returncode == 0 and bool(result.stdout.strip())

    def probe(self, context):
        base = {'name': self.name, 'path': self.path, 'available': True, 'functional': None,
                'authority': 'unverified', 'reason': ''}
        if self.name in IMAGE_MANAGERS:
            if context['kind'] not in ('image_based', 'mutable_native'):
                return dict(base, authority='out_of_scope', reason='Image status is only queried from a native root')
            try:
                if self.name == 'rpm-ostree':
                    if self.run_other('systemctl', 'is-active', 'rpm-ostreed.service').returncode:
                        return dict(base, reason='rpm-ostreed is inactive. Inspection did not start it')
                    status = self.call('status', '--json')
                elif self.name == 'bootc':
                    status = self.call('status', '--format=json')
                else:
                    status = self.call('admin', 'status', '--json')
                if status.returncode:
                    detail = (status.stderr or 'Image status query failed').strip()
                    privileged = any(value in detail.lower() for value in ('permission denied', 'root user', 'root privilege'))
                    return dict(base, functional=None if privileged else False,
                                query_status='insufficient_privileges' if privileged else 'failed', reason=detail)
                data = json.loads(status.stdout)
                booted = (any(isinstance(item, dict) and item.get('booted') is True
                              for item in data['deployments']) if self.name in ('rpm-ostree', 'ostree')
                          else bool(data['status']['booted']))
                return dict(base, functional=True, authority='image' if booted else 'unverified',
                            reason='Booted deployment verified' if booted else 'No booted deployment reported')
            except (QueryUnavailable, KeyError, AttributeError, ValueError, TypeError) as error:
                return dict(base, reason=str(error))

        try:
            if self.family == 'apt-get':
                native = self.apt('indextargets', '--format', '$(IDENTIFIER)', utility='apt-get')
                if native.returncode == 0:
                    native = self.apt('policy')
                if self.owns(self.path):
                    # apt-cache and apt-get must belong to the same root package DB.
                    native_owned = bool(self.tool('apt-cache') and self.owns(self.tool('apt-cache')))
                else:
                    native_owned = False
            elif self.family == 'pacman':
                native = self.pacman('-Qq', 'pacman')
                native_owned = self.owns(self.path)
            elif self.family == 'apk':
                native = self.apk('info', '-e', 'apk-tools')
                native_owned = self.owns(self.path)
            else:
                native = self.rpm('-qf', '--qf', '%{NAME}\n', self.path)
                if native.returncode and str(Path(self.path).resolve()) != self.path:
                    native = self.rpm('-qf', '--qf', '%{NAME}\n', str(Path(self.path).resolve()))
                native_owned = native.returncode == 0 and bool(native.stdout.strip())
                if native_owned:
                    native = self.frontend_probe()
            if native.returncode:
                return dict(base, functional=False, reason=(native.stderr or 'Native query did not complete').strip())
            os_files = [name for name in ('/usr/lib/os-release', '/etc/os-release') if (self.root / name.lstrip('/')).is_file()]
            owns_root = native_owned and any(self.owns(name) for name in os_files)
            authority = context['kind'] if owns_root and context['kind'] in ('mutable_native', 'container') else 'unverified'
            return dict(base, functional=True, authority=authority, root_owned=owns_root,
                        reason='Installed OS and frontend ownership verified' if owns_root else 'Root and frontend ownership could not be established')
        except QueryUnavailable as error:
            return dict(base, reason=str(error))

    def frontend_probe(self):
        if self.family == 'dnf':
            return self.dnf('repoquery', '--installed', '--queryformat', '%{name}\n', 'filesystem')
        return self.zypp('repos', cache=False)

    def copy_cache(self, source: Path) -> Path:
        """Copy metadata only, with a bounded footprint on low-resource hosts."""
        if self.cache is not None:
            return self.cache
        target = self.query.scratch / self.name
        target.mkdir(exist_ok=True)
        budget = min(128 * 1024**2, shutil.disk_usage(target).free // 16)
        entries = 0
        try:
            for directory, dirs, files in os.walk(source):
                dirs[:] = [name for name in dirs if name not in ('packages', 'pkg') and
                           not (Path(directory) / name).is_symlink()]
                entries += len(files) + len(dirs)
                if entries > 2048 or time.monotonic() >= self.query.deadline:
                    raise QueryUnavailable('Repository cache inspection budget reached')
                for name in files:
                    file = Path(directory) / name
                    if file.is_symlink() and name == '.repo_gpgcheck':
                        link = os.readlink(file)
                        if link in ('./true', './false', 'true', 'false'):
                            copy = target / file.relative_to(source)
                            copy.parent.mkdir(exist_ok=True, parents=True)
                            copy.symlink_to(link)
                        continue
                    if file.is_symlink() or name.endswith(('.rpm', '.lock', '.log')) or not file.is_file():
                        continue
                    info = file.stat()
                    budget -= info.st_size
                    if budget < 0:
                        raise QueryUnavailable('Repository cache exceeds the temporary inspection budget')
                    copy = target / file.relative_to(source)
                    copy.parent.mkdir(exist_ok=True, parents=True)
                    shutil.copyfile(file, copy)
                    os.utime(copy, ns=(info.st_atime_ns, info.st_mtime_ns))
        except OSError as error:
            raise QueryUnavailable('Repository metadata could not be copied: ' + str(error)) from error
        self.cache = target
        return target

    def dnf(self, *args, cache=False, quiet=True, timeout=4):
        version5 = self.name == 'dnf5' or Path(self.path).resolve().name == 'dnf5'
        source = self.root / ('var/cache/libdnf5' if version5 else 'var/cache/dnf')
        target = self.copy_cache(source) if cache else self.query.scratch / 'empty-cache'
        settings = [f'cachedir={target}', f'logdir={self.query.scratch}', f'persistdir={self.query.scratch}',
                    '*.skip_if_unavailable=False']
        if version5:
            settings.append(f'system_cachedir={target}')
        return self.call('--installroot=/', '--cacheonly', '--no-plugins' if version5 else '--noplugins',
                         *(['--quiet'] if quiet else []), *('--setopt=' + item for item in settings), *args,
                         timeout=timeout)

    def dnf_repository_policy(self):
        version5 = self.name == 'dnf5' or Path(self.path).resolve().name == 'dnf5'
        result = (self.dnf('repo', 'info', '--enabled', cache=True, quiet=False)
                  if version5 else self.dnf('repolist', '-v', cache=True, quiet=False))
        if result.returncode or any(
                line.strip() not in ('Updating and loading repositories:', 'Repositories loaded.')
                and not (not version5 and line.startswith('Last metadata expiration check: '))
                for line in result.stderr.splitlines() if line.strip()):
            return 'unavailable', result.stderr or result.stdout
        if version5:
            repo_ids = re.findall(r'^Repo ID\s*:\s*(\S+)', result.stdout, re.M)
            expiry = re.findall(r'^Metadata expire\s*:\s*(.+)$', result.stdout, re.M)
            date_format = '%Y-%m-%d %H:%M:%S'
        else:
            repo_ids = re.findall(r'^Repo-id\s*:\s*(\S+)', result.stdout, re.M)
            expiry = re.findall(r'^Repo-expire\s*:\s*(.+)$', result.stdout, re.M)
            date_format = '%a %b %d %H:%M:%S %Y'
        if not repo_ids or len(repo_ids) != len(expiry):
            return 'unavailable', 'Repository metadata freshness could not be verified.'
        now = datetime.now(timezone.utc)
        for entry in expiry:
            if re.fullmatch(r'never(?: \(last: [^)]+\))?', entry.strip(), re.I):
                continue
            match = re.fullmatch(r'(-?\d+) (?:seconds|second\(s\)) \(last: ([^)]+)\)', entry.strip())
            if not match:
                return 'unavailable', 'Repository metadata freshness could not be verified.'
            try:
                age = (now - datetime.strptime(match[2].strip(), date_format).replace(tzinfo=timezone.utc)).total_seconds()
            except ValueError:
                return 'unavailable', 'Repository metadata age is unavailable.'
            if age < 0 or (int(match[1]) != -1 and age >= int(match[1])):
                return 'expired', 'Repository metadata is expired.'
        return 'cached', '\n'.join(line for line in result.stdout.splitlines() if not line.startswith('cachedir:'))

    def zypp(self, *args, cache=True, timeout=4):
        source = self.root / 'var/cache/zypp'
        if cache:
            target = self.copy_cache(source)
        else:
            target = self.query.scratch / 'empty-cache'
        # Retain raw metadata and its solver cache together. A solver cache
        # without its matching raw metadata can cause zypper to fetch metadata
        # even with --no-refresh.
        options = ['--cache-dir', str(target), '--raw-cache-dir', str(target / 'raw'),
                   '--solv-cache-dir', str(target / 'solv'), '--pkg-cache-dir', str(target / 'packages')]
        # Older zypper versions do not implement --servicesd-dir. It is only
        # needed to isolate configured repository services, not on a root with
        # none. Keep the isolation requirement when services are present.
        if self.zypp_has_services():
            empty = self.query.scratch / 'no-services'
            empty.mkdir(exist_ok=True)
            options.extend(('--servicesd-dir', str(empty)))
        return self.call('--root', '/', '--non-interactive', '--no-refresh', '--xmlout', *options, *args, timeout=timeout)

    def zypp_has_services(self):
        for name in ('etc/zypp/services.d', 'usr/lib/zypp/plugins/services'):
            try:
                if any((self.root / name).iterdir()):
                    return True
            except FileNotFoundError:
                continue
            except OSError as error:
                raise QueryUnavailable('Repository service configuration could not be verified.') from error
        return False

    def pacman(self, *args, timeout=4):
        return self.call('--root', '/', '--dbpath', '/var/lib/pacman',
                         '--logfile', str(self.query.scratch / 'pacman.log'), *args, timeout=timeout)

    def apk(self, *args, timeout=4):
        return self.call('--root', '/', '--no-network', *args, timeout=timeout)

    def metadata(self):
        if self.family == 'apt-get':
            policy = self.apt('policy')
            cached = policy.returncode == 0 and bool(re.search(r'^\s*\d+\s+(?!/var/lib/dpkg/status)\S+.+Packages\s*$', policy.stdout, re.M))
            expiry = apt_metadata_expired(self.root / 'var/lib/apt/lists')
            return 'expired' if cached and expiry else 'cached' if cached else 'unavailable'
        if self.family == 'pacman':
            conf = self.run_other('pacman-conf', '--repo-list')
            aliases = conf.stdout.splitlines() if conf.returncode == 0 else []
            sync = self.root / 'var/lib/pacman/sync'
            if aliases and all(PACKAGE_NAME.fullmatch(repo) and (sync / (repo + '.db')).is_file()
                               for repo in aliases):
                self.repo_aliases = tuple(aliases)
                return 'cached'
            return 'unavailable'
        if self.family == 'apk':
            response = self.apk('policy', 'apk-tools')
            return ('cached' if response.returncode == 0 and not response.stderr.strip()
                    and self.apk_has_archive(response.stdout) else 'unavailable')
        if self.family == 'zypper':
            response = self.zypp('repos', cache=False)
            if response.returncode:
                return 'unavailable'
            aliases = [row.get('alias') for row in ElementTree.fromstring(response.stdout).iter('repo')
                       if row.get('enabled') in ('1', 'true', 'yes')]
            cache = self.root / 'var/cache/zypp'
            if aliases and all(alias and PACKAGE_NAME.fullmatch(alias)
                               and (cache / 'solv' / alias / 'solv').is_file()
                               and (cache / 'solv' / alias / 'cookie').is_file()
                               and any((cache / 'raw' / alias / name).is_file()
                                       for name in ('repodata/repomd.xml', 'content', 'directory.yast'))
                               for alias in aliases):
                self.repo_aliases = tuple(aliases)
                return 'cached'
            return 'unavailable'
        response = self.dnf('repoquery', '--available', '--queryformat', '%{name}\n', 'filesystem', cache=True)
        if response.returncode or 'filesystem' not in response.stdout.split():
            return 'unavailable'
        state, _ = self.dnf_repository_policy()
        return state

    def providers(self, capability):
        """Native file/virtual lookups where supported, verified name hints elsewhere."""
        names = capability['packages'].get(self.family, ())
        files = capability['files']
        installed, available = set(), set()
        file_lookup = False
        if self.family == 'apt-get' and files and self.tool('apt-file'):
            for name in files[:2]:
                result = self.apt('search', '--regexp', '^' + re.escape(name.lstrip('/')) + '$', utility='apt-file')
                if result.returncode in (0, 1):
                    file_lookup = True
                if result.returncode == 0:
                    names = (*names, *(line.partition(': ')[0] for line in result.stdout.splitlines() if ': ' in line))
        names = tuple(dict.fromkeys(name for name in names if PACKAGE_NAME.fullmatch(name)))[:8]
        if self.family == 'dnf' and files:
            native_arch = self.rpm('--eval', '%{_arch}')
            arch = native_arch.stdout.strip()
            if native_arch.returncode or not PACKAGE_NAME.fullmatch(arch):
                raise QueryUnavailable('Native RPM architecture could not be verified')
            result = self.dnf('repoquery', '--available', '--arch=' + arch + ',noarch',
                              '--queryformat', '%{name}\n', '--whatprovides', ','.join(files), cache=True)
            if result.returncode:
                raise QueryUnavailable(result.stderr or 'DNF provider query failed')
            available.update(result.stdout.split())
        elif (self.family == 'pacman' and files and self.repo_aliases and
              all((self.root / 'var/lib/pacman/sync' / (repo + '.files')).is_file() for repo in self.repo_aliases)):
            file_lookup = True
            result = self.pacman('-F', '--machinereadable', *files)
            if result.returncode not in (0, 1) or result.stderr.strip():
                raise QueryUnavailable(result.stderr or 'Pacman file metadata unavailable')
            names = tuple(dict.fromkeys((*names, *(parts[1] for line in result.stdout.splitlines()
                                                   for parts in (line.split('\0'),)
                                                   if len(parts) == 4 and PACKAGE_NAME.fullmatch(parts[1])))))[:8]
        elif self.family == 'zypper' and files:
            result = self.zypp('search', '--type', 'package', '--provides', '--match-exact', *self.zypp_repos(), *files)
            if result.returncode not in (0, 104):
                raise QueryUnavailable(result.stderr or 'Zypper provider query failed')
            if result.returncode == 0:
                available.update(row.get('name', '') for row in ElementTree.fromstring(result.stdout).iter('solvable')
                                 if row.get('status') != 'installed')
        elif self.family == 'apk' and capability.get('apk_virtual'):
            if self.apk_major is None:
                version = self.apk('--version')
                match = re.search(r'apk-tools (\d+)\.', version.stdout)
                self.apk_major = int(match[1]) if match else 0
            if self.apk_major >= 3:
                result = self.apk('query', '--from', 'repositories', '--match', 'name,provides',
                                  '--all-matches', '--fields', 'name', '--format', 'json', capability['apk_virtual'])
                if result.returncode or result.stderr.strip():
                    raise QueryUnavailable(result.stderr or 'APK provider query failed')
                found = [row['name'] for row in json.loads(result.stdout) if isinstance(row, dict) and 'name' in row]
            else:
                result = self.apk('search', '-e', '-q', capability['apk_virtual'])
                if result.returncode or result.stderr.strip():
                    raise QueryUnavailable(result.stderr or 'APK provider query failed')
                found = result.stdout.split()
            names = tuple(dict.fromkeys((*names, *(name for name in found if PACKAGE_NAME.fullmatch(name)))))[:8]
        if names:
            self.named_providers(names, available, installed)
        searched = (names or file_lookup or (files and self.family in ('dnf', 'zypper'))
                    or (capability.get('apk_virtual') and self.family == 'apk'))
        return (sorted(name for name in available if PACKAGE_NAME.fullmatch(name)),
                sorted(name for name in installed if PACKAGE_NAME.fullmatch(name)), bool(searched))

    def zypp_repos(self):
        return ['--repo=' + alias for alias in self.repo_aliases]

    def installed_providers(self, capability):
        """Query native installed metadata independently of repo availability."""
        candidates = tuple(capability['packages'].get(self.family, ()))
        files = capability['files'][:4]
        if self.family in ('dnf', 'zypper'):
            result = self.rpm('-q', '--qf', '%{NAME}\n', *candidates) if candidates else None
            names = set(result.stdout.split()) & set(candidates) if result else set()
            if files:
                result = self.rpm('-q', '--whatprovides', '--qf', '%{NAME}\n', *files)
                names.update(line for line in result.stdout.splitlines() if PACKAGE_NAME.fullmatch(line))
            return sorted(names)
        if not candidates:
            return []
        if self.family == 'apt-get':
            result = self.run_other('dpkg-query', '--admindir=/var/lib/dpkg', '-W',
                                    '-f=${binary:Package}\t${db:Status-Status}\n', *candidates)
            return sorted({parts[0].split(':')[0] for line in result.stdout.splitlines()
                           for parts in (line.split('\t'),)
                           if len(parts) == 2 and parts[1] == 'installed' and parts[0].split(':')[0] in candidates})
        result = self.pacman('-Qq', *candidates) if self.family == 'pacman' else self.apk('info', '-e', *candidates)
        return sorted(set(result.stdout.split()) & set(candidates))

    def named_providers(self, names, available, installed):
        if self.family == 'apt-get':
            result = self.apt('policy', *names)
            if result.returncode or result.stderr.strip():
                raise QueryUnavailable(result.stderr or 'APT policy query failed')
            madison = self.apt('madison', *names)
            if madison.returncode or madison.stderr.strip():
                raise QueryUnavailable(madison.stderr or 'APT archive query failed')
            archive_versions = {tuple(field.strip() for field in line.split('|')[:2])
                                for line in madison.stdout.splitlines() if ' Packages' in line}
            for block in re.split(r'(?=^\S+:\s*$)', result.stdout, flags=re.M):
                name = block.partition(':')[0]
                if name not in names:
                    continue
                current = re.search(r'^\s*Installed: (\S+)', block, re.M)
                candidate = re.search(r'^\s*Candidate: (\S+)', block, re.M)
                if current and current[1] != '(none)':
                    installed.add(name)
                if candidate and (name, candidate[1]) in archive_versions:
                    available.add(name)
            return
        if self.family == 'dnf':
            result = self.dnf('repoquery', '--available', '--queryformat', '%{name}\n', *names, cache=True)
            if result.returncode:
                raise QueryUnavailable(result.stderr or 'DNF package query failed')
            available.update(set(result.stdout.split()) & set(names))
            result = self.rpm('-q', '--qf', '%{NAME}\n', *names)
            installed.update(set(result.stdout.split()) & set(names))
            return
        if self.family == 'pacman':
            result = self.pacman('-Si', *names)
            unexpected = [line for line in result.stderr.splitlines() if 'was not found' not in line]
            if unexpected or result.returncode not in (0, 1):
                raise QueryUnavailable(result.stderr or 'Pacman sync metadata unavailable')
            available.update(set(re.findall(r'^Name\s*:\s*(\S+)', result.stdout, re.M)) & set(names))
            result = self.pacman('-Qq', *names)
            installed.update(set(result.stdout.split()) & set(names))
            return
        if self.family == 'zypper':
            result = self.zypp('search', '--type', 'package', '--match-exact', *self.zypp_repos(), *names)
            if result.returncode not in (0, 104):
                raise QueryUnavailable(result.stderr or 'Zypper package query failed')
            if result.returncode == 0:
                for row in ElementTree.fromstring(result.stdout).iter('solvable'):
                    name = row.get('name')
                    if name in names:
                        (installed if row.get('status') == 'installed' else available).add(name)
            return
        result = self.apk('policy', *names)
        if result.returncode or result.stderr.strip():
            raise QueryUnavailable(result.stderr or 'APK package metadata unavailable')
        name = None
        for line in result.stdout.splitlines():
            if line and not line[0].isspace():
                name = line.removesuffix(':').removesuffix(' policy')
            elif name in names and line.strip() == '/lib/apk/db/installed':
                installed.add(name)
            elif name in names and self.apk_has_archive(line):
                available.add(name)

    @staticmethod
    def apk_has_archive(text):
        return any(re.match(r'^\s+(?:@\S+\s+)?(https?://|file:|/\S)', line)
                   and not line.rstrip().endswith('/lib/apk/db/installed') for line in text.splitlines())


def apt_metadata_expired(directory: Path) -> bool:
    """An explicit expiry is evidence. Unknown freshness stays unknown."""
    for limit, release in enumerate(directory.glob('*Release')):
        if limit >= 64:
            break
        value = re.search(r'^Valid-Until:\s*(.+)$', read_file(release), re.M)
        if value:
            try:
                if parsedate_to_datetime(value[1]) < datetime.now(timezone.utc):
                    return True
            except (ValueError, TypeError):
                continue
    return False


def discover_managers(query, context, tool=system_tool, root=Path('/')):
    records, candidates = [], []
    seen = set()
    for name in MANAGERS:
        path = tool(name)
        if not path:
            observed = shutil.which(name)
            records.append({'name': name, 'available': bool(observed), 'path': observed,
                            'functional': None, 'authority': 'unverified',
                            'reason': 'Outside trusted OS tool paths' if observed else 'Executable not found'})
            continue
        # dnf and dnf5 often share a symlink. Other names can be multicall tools.
        identity = Path(path).resolve() if name.startswith('dnf') else name
        if identity in seen:
            records.append({'name': name, 'path': path, 'available': True, 'functional': None,
                            'authority': 'alias', 'reason': 'Same frontend executable as a queried DNF variant'})
            continue
        seen.add(identity)
        manager = PackageManager(name, path, query, tool, root)
        record = manager.probe(context)
        records.append(record)
        if record['authority'] in ('mutable_native', 'container'):
            candidates.append(manager)
    images = [r['name'] for r in records if r['authority'] == 'image']
    if images or context['kind'] == 'image_based':
        return dict(context, kind='image_based', image_managers=images), records, None, 'image_managed'
    if len(candidates) > 1:
        return context, records, None, 'ambiguous_managers'
    if not candidates:
        return context, records, None, 'authority_unverified'
    return context, records, candidates[0], 'selected'

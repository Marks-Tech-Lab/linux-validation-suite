"""On-demand data runtime. No permanent unit, account, install record or updater.

Session consent binds the source and bootstrap. Preparation binds the OS tools.
ROOT_STAGER is the narrow reviewed OS-Python bootstrap: it does not import or
execute repository Python. Only its protected, hash-verified copy may execute.
"""
from pathlib import Path
from contextlib import contextmanager
import hashlib
import json
import os
import pwd
import re
import signal
import shutil
import socket
import stat
import subprocess
import sys
from tempfile import mkdtemp
import time
from uuid import uuid4

from .lvs_storage_thermal_runtime import TRANSIENT_BASE as BASE, TRANSIENT_MODE as MODE

ROOT=Path(__file__).resolve().parents[1]
ENV=dict(PATH='/usr/bin:/bin',HOME='/root',LC_ALL='C',PYTHONDONTWRITEBYTECODE='1')
LEGACY_BLOCK = 'Legacy Thermal Assist service requires separately approved retirement'
THERMAL_SOURCE_REQUIRED = ('native/storage_thermal_guard.c', 'native/storage_thermal_launch.c',
                           'native/storage_thermal_confidential.c', 'scripts/storage_thermal_acceptance.py',
                           'scripts/storage_thermal_prepare.py', 'Modules/lvs_storage_thermal_runtime.py',
                           'Modules/lvs_storage_thermal_service.py', 'Modules/lvs_storage_thermal_stage.py',
                           'Modules/lvs_storage_thermal_runner.py', 'Modules/lvs_storage_thermal_recovery.py')
# Fixed code, no interpolation, shell, eval, repository import or arbitrary entry.
# The reviewed manifest is an operator approval input, not a self-attestation.
ROOT_STAGER=r'''
import os,sys,json,hashlib,stat,tempfile
from pathlib import Path
if os.getuid()!=0 or len(sys.argv)!=5:raise SystemExit('explicit sudo bootstrap required')
source,approved,expected_uid,approved_source=sys.argv[1:]
uid=int(os.environ.get('SUDO_UID','-1'))
if uid<=0 or str(uid)!=expected_uid or any(len(d)!=64 or any(c not in '0123456789abcdef'for c in d) for d in (approved,approved_source)):raise SystemExit('operator/approval mismatch')
os.environ.clear();os.environ.update(PATH='/usr/bin:/bin',HOME='/root',LC_ALL='C',PYTHONDONTWRITEBYTECODE='1')
def trusted(p):
 for a in (p,*p.parents):
  s=a.lstat()
  if s.st_uid!=0 or s.st_mode&0o022 or not stat.S_ISDIR(s.st_mode):raise SystemExit('unsafe runtime ancestor')
def read(root,name,limit):
 parts=name.split('/')
 if not parts or any(x in ('','.','..')for x in parts)or name.startswith('/')or len(name)>512:raise SystemExit('unsafe input path')
 fd=os.open(root,os.O_PATH|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
 try:
  for part in parts[:-1]:
   nxt=os.open(part,os.O_PATH|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=fd);os.close(fd);fd=nxt
  pin=os.open(parts[-1],os.O_PATH|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=fd)
  try:
   s=os.fstat(pin)
   if not stat.S_ISREG(s.st_mode)or s.st_uid!=uid or s.st_mode&0o022 or s.st_nlink!=1 or s.st_size>limit:raise SystemExit('invalid source file ownership/type/size')
   actual=os.open('/proc/self/fd/'+str(pin),os.O_RDONLY|os.O_NONBLOCK|os.O_CLOEXEC)
   try:
    data=bytearray()
    while len(data)<=limit:
     part=os.read(actual,min(65536,limit+1-len(data)))
     if not part:break
     data+=part
    if len(data)!=s.st_size or len(data)>limit:raise SystemExit('changing source')
    return bytes(data)
   finally:os.close(actual)
  finally:os.close(pin)
 finally:os.close(fd)
raw=read(source,'manifest.json',262144)
if hashlib.sha256(raw).hexdigest()!=approved:raise SystemExit('unapproved manifest')
m=json.loads(raw)
if set(m)!={'contract','source','uid','gid','files','backend'}or m.get('contract')!='lvs.storage_thermal.offline_bundle.v1'or type(m.get('uid'))is not int or m['uid']!=uid or type(m.get('files'))is not dict or not 1<=len(m['files'])<=1024:raise SystemExit('invalid approved inventory')
if not isinstance(m['source'],dict)or m['source'].get('digest')!=approved_source:raise SystemExit('source differs from independent approval')
base=Path('/run/lvs-thermal-on-demand');trusted(base.parent)
try:
 base.mkdir(mode=0o755);base.chmod(0o755)
except FileExistsError:pass
trusted(base)
if base.stat().st_mode&0o555!=0o555:raise SystemExit('existing runtime root is not traversable')
root=Path(tempfile.mkdtemp(prefix=str(uid)+'-',dir=base));total=0
for name,h in m['files'].items():
 if type(name)is not str or type(h)is not str or len(h)!=64:raise SystemExit('invalid approved entry')
 data=read(source,name,33554432);total+=len(data)
 if total>268435456 or hashlib.sha256(data).hexdigest()!=h:raise SystemExit('approved bytes changed')
 p=root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
 p.chmod(0o711 if name=='runtime/build/fio' else 0o644)
(root/'manifest.json').write_bytes(raw)
# Verify the v1 execution-source protocol BEFORE importing any snapshot code.
def in_scope(name):
 p=Path(name)
 if any(x.startswith('.')or x=='__pycache__'for x in p.parts):return False
 if len(p.parts)==1:return p.suffix in ('.py','.sh')or(p.name.startswith('requirements')and p.suffix=='.txt')
 return ((p.parts[0]=='Modules'and p.suffix=='.py')or(p.parts[0]=='native'and p.suffix in ('.py','.c','.h','.comp','.glsl'))or(p.parts[0]=='scripts'and p.suffix=='.sh')or(p.parts[0]=='profiles'and len(p.parts)==2 and p.suffix=='.json'))
records=sorted([[n[8:],h]for n,h in m['files'].items()if n.startswith('runtime/')and in_scope(n[8:])])
extras={'launch.py','preparation.json','runtime/scripts/storage_thermal_acceptance.py','runtime/build/fio','runtime/build/storage_thermal_guard','runtime/build/storage_thermal_launch.so','runtime/build/storage_thermal_confidential.so'}
if set(m['files'])!={('runtime/'+n)for n,h in records}|extras:raise SystemExit('unexpected executable snapshot inventory')
required={'linux_validation_suite.py','Modules/lvs_core.py','native/cpu_stress_helper.c','native/memory_stress_helper.c'}
fingerprint=hashlib.sha256(json.dumps(['lvs_execution_source_v1',records],sort_keys=True,separators=(',',':'),ensure_ascii=True).encode()).hexdigest()
expected=dict(scope='lvs_execution_source_v1',algorithm='sha256',file_count=len(records),digest=fingerprint,status='complete',error_count=0)
if fingerprint!=approved_source or m.get('source')!=expected or type(m['source'].get('file_count'))is not int or type(m['source'].get('error_count'))is not int or not required<={n for n,h in records}:raise SystemExit('execution-source approval mismatch before import')
# No user code has run. All subsequent imports are protected approved bytes.
root.chmod(0o755);sys.path.insert(0,str(root/'runtime'));sys.dont_write_bytecode=True
from Modules.lvs_storage_thermal_transient import bootstrap_staged
print(json.dumps(bootstrap_staged(root,approved)),flush=True)
'''


class RetirementBootstrapRefused(ValueError):
    """Legacy check failed before this candidate could launch or reserve an identity."""


def bootstrap_staged(root, approved):
    """The stager owns this newly allocated tree until service handoff."""
    try:
        return bootstrap(root, approved)
    except RetirementBootstrapRefused:
        import shutil
        shutil.rmtree(root)
        raise


def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def tool(name):
    from .lvs_storage_thermal_system import owned_path
    return str(owned_path(Path('/usr/bin', name).resolve(strict=True)))


def candidate():
    """Local metadata only; never start a process or elevate during inspection."""
    from .lvs_storage_thermal_runtime import on_demand_candidate
    return on_demand_candidate()


def session_inputs():
    """Bind the startup grant to exact source bytes and the fixed root stager."""
    if os.getuid() == 0:
        raise ValueError('Use LVS as the normal operator')
    from .lvs_source_provenance import collect_source_provenance
    provenance = collect_source_provenance(ROOT)
    source, git = provenance['source'], provenance['git']
    if source['status'] != 'complete' or any(not (ROOT / name).is_file() for name in THERMAL_SOURCE_REQUIRED):
        raise ValueError('The LVS execution-source snapshot is incomplete')
    if git.get('status') == 'absent':
        association, commit = 'absent', ''
    elif git.get('scoped_commit_match') is True and git.get('tracked_worktree_state') == 'clean':
        association, commit = 'verified', git['commit']
    else:
        raise ValueError('The Git checkout must match a clean, committed source snapshot')
    # These two legacy preparation inputs are outside the published v1 source
    # scope. Bind them to the grant separately without redefining that scope.
    preparation_inputs = {}
    for name in ('scripts/storage_thermal_prepare.py', 'scripts/storage_thermal_acceptance.py'):
        path = ROOT / name
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode) or before.st_size > 1024 * 1024:
            raise ValueError('Invalid Thermal Assist preparation source: ' + name)
        with path.open('rb') as stream:
            data = stream.read(1024 * 1024 + 1)
        after = path.lstat()
        if (len(data) != before.st_size or (before.st_ino, before.st_dev, before.st_mtime_ns, before.st_size) !=
                (after.st_ino, after.st_dev, after.st_mtime_ns, after.st_size)):
            raise ValueError('Thermal Assist preparation source changed: ' + name)
        preparation_inputs[name] = hashlib.sha256(data).hexdigest()
    return dict(source=source, commit=commit, git_association=association,
                stager_sha256=hashlib.sha256(ROOT_STAGER.encode()).hexdigest(), preparation_inputs=preparation_inputs)


def source_review_text(value):
    association = ('Verified local Git commit ' + value['commit'] if value['commit']
                   else 'Git association unavailable for this source copy')
    return (association + '\nExecution source SHA-256 ' + value['source']['digest'] +
            '\nThis fingerprint identifies the bytes. Approve only if you independently trust this source and its tools.')


class PreparationUnavailable(ValueError):
    """A preparation failure with a message suitable for the operator."""

    def __init__(self, operator_reason, detail):
        super().__init__(detail)
        self.operator_reason = operator_reason


def system_tools():
    """Bind the native build tools and select a qualified fio source."""
    from .lvs_native_helpers import find_c_compiler
    from .lvs_storage_thermal_backend import executable_identity
    from . import lvs_storage_thermal_fio as bundled

    def identify(name):
        observed = executable_identity(tool(name))
        return dict(path=observed['path'], sha256=observed['sha256'])

    def compiler_path(name):
        try:
            return tool(name)
        except FileNotFoundError:
            return None

    try:
        path = find_c_compiler(compiler_path)
        if path is None:
            raise ValueError('Existing executable native C compiler required')
        observed = executable_identity(path)
        compiler = dict(path=observed['path'], sha256=observed['sha256'])
    except (OSError, ValueError) as exc:
        raise PreparationUnavailable('A trusted native C compiler is unavailable; see Dependency Check', str(exc)) from exc
    try:
        fio = identify('fio')
        require_fio_version(fio['path'])
    except (OSError, ValueError) as system_error:
        try:
            make = identify('make')
        except (OSError, ValueError) as exc:
            raise PreparationUnavailable('GNU make is needed to build the bundled fio; see Dependency Check',
                                         str(system_error) + '\n' + str(exc)) from exc
        try:
            bundled.approved_source(ROOT)
        except (OSError, ValueError) as exc:
            raise PreparationUnavailable('Bundled fio source could not be verified; check the LVS checkout',
                                         str(system_error) + '\n' + str(exc)) from exc
        return dict(fio={'archive_sha256': bundled.ARCHIVE_SHA256}, compiler=compiler, make=make)
    return dict(fio=fio, compiler=compiler)


def require_fio_version(path):
    try:
        version = subprocess.run([path, '--version'], check=True, env=ENV, capture_output=True,
                                 text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise PreparationUnavailable('System fio could not be checked', str(exc)) from exc
    if version != 'fio-3.42':
        raise PreparationUnavailable('Thermal Assist requires qualified system fio 3.42',
                                     'Unqualified system fio version: ' + version)


def platform_status():
    """Optional dependency diagnostic without preparation, device I/O or sudo."""
    from .lvs_storage_thermal_runtime import on_demand_candidate
    from .lvs_storage_thermal_smart import smartctl_dependency

    dependencies = {'smartctl': smartctl_dependency()}
    try:
        if not on_demand_candidate():
            raise ValueError('Native systemd with unified cgroups and trusted OS tools is required')
        tools = system_tools()
    except PreparationUnavailable as exc:
        return dict(status='UNAVAILABLE', ready=False, reason=exc.operator_reason, detail=str(exc), dependencies=dependencies,
                    action='Check the Thermal Assist platform requirements in the LVS setup guide.')
    except (OSError, ValueError, RuntimeError) as exc:
        return dict(status='UNAVAILABLE', ready=False, reason='Supported native systemd and trusted OS tools are required.',
                    dependencies=dependencies,
                    detail=str(exc), action='Normal-user LVS features remain available where supported.')
    reason = ('LVS can prepare bundled fio offline using the native toolchain.' if 'make' in tools
              else 'Native systemd and qualified system fio were detected.')
    return dict(status='PREREQUISITES_DETECTED', ready=False, reason=reason, dependencies=dependencies,
                build_path='bundled_fio' if 'make' in tools else 'system_fio',
                action='Enable Thermal Assist in your test. Review and run checks effective readiness.')


def prepare_candidate(*, previous=None):
    """Build an unprivileged candidate using existing qualification helpers."""
    from scripts.storage_thermal_prepare import LAUNCHER, prepare
    from . import lvs_storage_thermal_fio as bundled
    inputs = session_inputs()
    source = inputs['source']
    tools = system_tools()
    if previous is not None:
        if previous.get('system_tools') != tools:
            raise PreparationUnavailable('System tools changed; restart LVS to authorize again',
                                         'Platform tool identity changed after preparation')
        if _candidate_unchanged(previous, inputs, tools):
            return previous
    parent=ROOT/'build/thermal-on-demand';parent.mkdir(parents=True, exist_ok=True)
    workspace = Path(mkdtemp(prefix=source['digest'][:20] + '-', dir=parent))
    destination = workspace / 'bundle'
    try:
        compiler = tools['compiler']['path']
        fio_origin = None
        if 'make' in tools:
            make = tools['make']['path']
            fio = bundled.build(ROOT, workspace, compiler, make, ENV)
            fio_hash = digest(fio)
            fio_origin = dict(source=bundled.ARCHIVE, sha256=tools['fio']['archive_sha256'],
                              make=tools['make'], configure_flags=bundled.CONFIGURE_FLAGS)
        else:
            fio = Path(tools['fio']['path'])
            fio_hash = tools['fio']['sha256']
        result = prepare(destination, fio, root=ROOT, compiler=compiler, build_env=ENV,
                         **({'fio_origin': fio_origin} if fio_origin else {}))
        raw = (destination / 'manifest.json').read_bytes()
        m = json.loads(raw)
        build = json.loads((destination / 'preparation.json').read_text())
        expected_compiler = tools['compiler']
        if (hashlib.sha256(raw).hexdigest() != result['manifest_sha256'] or m['source'] != source
                or m['files']['runtime/build/fio'] != fio_hash
                or m['files']['launch.py'] != hashlib.sha256(LAUNCHER.encode()).hexdigest()
                or m['files']['runtime/scripts/storage_thermal_acceptance.py'] !=
                inputs['preparation_inputs']['scripts/storage_thermal_acceptance.py']
                or build['fio_path'] != str(fio.resolve())
                or any(build['compiler'][key] != value for key, value in expected_compiler.items())):
            raise ValueError('Prepared authority mismatch')
        if session_inputs() != inputs or system_tools() != tools:
            raise ValueError('LVS source or tools changed during preparation')
    except BaseException as exc:
        shutil.rmtree(workspace, ignore_errors=True)
        if not isinstance(exc, (subprocess.SubprocessError, OSError, ValueError, KeyError)):
            raise
        raise PreparationUnavailable(
            'Thermal Assist tools could not be prepared; check platform requirements',
            repr(exc) + ' ' + str(getattr(exc, 'stderr', '') or '')[-2000:]) from exc
    return dict(inputs, bundle=str(destination), manifest_sha256=result['manifest_sha256'],
                system_tools=tools, tools={k:v for k,v in m['files'].items() if k.startswith('runtime/build/')},
                build=build)


def _candidate_unchanged(previous, inputs, tools):
    """Recheck a previously approved snapshot. Root still pins every byte again."""
    try:
        if previous['system_tools'] != tools or any(previous.get(k) != v for k, v in inputs.items()):
            return False
        root = Path(previous['bundle'])
        raw = (root / 'manifest.json').read_bytes()
        if hashlib.sha256(raw).hexdigest() != previous['manifest_sha256']:
            return False
        files = json.loads(raw)['files']
        return all(not (root / name).is_symlink() and digest(root / name) == expected
                   for name, expected in files.items())
    except (OSError, KeyError, ValueError, TypeError):
        return False


def approval_text(value):
    """Concise approval with an exact identity and a full local evidence path."""
    return (
        'Authorize a temporary privileged Thermal Assist helper for internal data drives?\n'
        f"{source_review_text(value)}\n"
        f"Prepared manifest SHA-256 {value['manifest_sha256']}\n"
        f"Qualified {value['build']['fio_version']}; native guard and bootstrap verified.\n"
        'Approval applies to these exact bytes in this LVS session.\n'
        f"Full compiler, tool and file evidence: {value['bundle']}"
    )


def approval_identity(value):
    """Bind reuse to the exact root bootstrap and manifest bytes."""
    return value['stager_sha256'], value['manifest_sha256']


def start(value):
    """Only after foreground exact-source approval and existing sudo validation."""
    command=[tool('sudo'),'-n',tool('python3'),'-I','-B','-c',ROOT_STAGER,
             value['bundle'],value['manifest_sha256'],str(os.getuid()),value['source']['digest']]
    # Keep sudo on the original terminal for tty-scoped timestamps. A terminal
    # interrupt may cancel the caller, but must not kill the startup transaction.
    mask = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT})
    try:
        result=subprocess.run(command,check=False,capture_output=True,text=True,timeout=90)
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, mask)
    if result.returncode:
        detail = 'Temporary runtime bootstrap refused: ' + result.stderr
        if LEGACY_BLOCK in result.stderr:
            message = ('Legacy Thermal Assist retirement needs administrator verification. '
                       'Preserve recovery and retirement evidence')
            raise PreparationUnavailable(message, detail)
        raise PreparationUnavailable('The protected Thermal Assist helper could not start. Review diagnostics', detail)
    return json.loads(result.stdout)


def systemctl(*args,check=True):
    result=subprocess.run([tool('systemctl'),*args],env=ENV,capture_output=True,text=True,timeout=30)
    if check and result.returncode:raise ValueError('systemd operation failed: '+result.stderr[-1000:])
    return result.stdout.strip()


def verify_legacy_units():
    """Refuse competing legacy units across operators without changing them."""
    for command, state_column, allowed in (
        ('list-unit-files', 1, {'masked'}),
        ('list-units', 2, {'inactive', 'failed'}),
    ):
        # Recent systemd returns 1 for an empty patterned list. Inspect the
        # inventory so an absent legacy installation and a failed query differ.
        for line in systemctl(command, '--all', '--plain', '--no-legend').splitlines():
            fields = line.split()
            if fields and re.fullmatch(r'lvs-thermal-[0-9]+\.service', fields[0]):
                if len(fields) <= state_column or fields[state_column] not in allowed:
                    raise ValueError(LEGACY_BLOCK + ': ' + fields[0])


def _reservation_state(unit):
    if not re.fullmatch(r'lvs-ta-[a-f0-9]{16}\.service', unit):
        raise ValueError('invalid temporary identity unit')
    name = unit.removesuffix('.service')
    expected = dict(Id=unit, Transient='yes', Type='oneshot', User=name, DynamicUser='yes',
                    RemainAfterExit='yes', ActiveState='active', SubState='exited',
                    MainPID='0', ControlPID='0')
    fields = (*expected, 'ControlGroup', 'InvocationID')
    reply = systemctl('show', unit, '--all', *('--property=' + key for key in fields))
    state = dict(line.split('=', 1) for line in reply.splitlines() if '=' in line)
    group = '/system.slice/' + unit
    invocation = state.get('InvocationID', '')
    if (any(state.get(key) != value for key, value in expected.items())
            or state.get('ControlGroup') not in ('', group)
            or not re.fullmatch('[0-9a-f]{32}', invocation) or invocation == '0' * 32):
        raise ValueError('Temporary identity unit ownership is uncertain')
    cgroup = Path('/sys/fs/cgroup') / group.lstrip('/')
    try:
        events = (cgroup / 'cgroup.events').read_text().splitlines()
    except FileNotFoundError:
        if cgroup.exists():
            raise ValueError('Temporary identity group status is unavailable')
    else:
        if 'populated 0' not in events:
            raise ValueError('Temporary identity group still contains processes')
    return state


def identity(root,manifest, *, reserved):
    """Reserve a dynamic UID with a process-free active transient identity unit.

    It is released only after confirmed root-service quiescence and recovery.
    Neither /etc/passwd nor /etc/group is modified. System access is forbidden.
    """
    from .lvs_storage_thermal_system import owned_path
    unit=manifest['identity_unit'];name=unit.removesuffix('.service')
    if not re.fullmatch('lvs-ta-[a-f0-9]{16}',name):raise ValueError('invalid identity unit')
    try:pwd.getpwnam(name)
    except KeyError:pass
    else:raise ValueError('dynamic name already allocated')
    if systemctl('show',unit,'--property=LoadState','--value',check=False) != 'not-found':
        raise ValueError('temporary identity unit already exists')
    out=root/'identity.json'
    program='import os,json;print(json.dumps([os.getuid(),os.getgid()]))'
    subprocess.run([tool('systemd-run'),'--quiet','--unit='+unit,'--property=Type=oneshot','--property=RemainAfterExit=yes',
        '--property=DynamicUser=yes','--property=User='+name,'--property=UMask=0077','--property=StandardOutput=file:'+str(out),
        tool('python3'),'-I','-B','-c',program],check=True,capture_output=True,env=ENV,timeout=30)
    reserved()
    end=time.monotonic()+15
    while systemctl('show',unit,'--property=SubState','--value')!='exited':
        if time.monotonic()>=end:raise ValueError('dynamic identity not established')
        time.sleep(.1)
    owned_path(out);uid,gid=json.loads(out.read_text())
    if any(type(x)is not int or not 61184<=x<=65519 for x in (uid,gid))or uid==manifest['uid']:
        raise ValueError('invalid dynamic identity allocation')
    if any(p.pw_uid==uid and p.pw_name!=name for p in pwd.getpwall()):raise ValueError('dynamic UID collides with static account')
    state = _reservation_state(unit)
    try:
        account = pwd.getpwnam(name)
    except KeyError:
        raise ValueError('Temporary identity cannot be resolved') from None
    if (account.pw_uid, account.pw_gid) != (uid, gid) or _reservation_state(unit) != state:
        raise ValueError('Temporary identity changed during allocation')
    manifest['identity_invocation'] = state['InvocationID']
    return uid,gid


def verify_identity(manifest):
    unit=manifest['identity_unit'];name=unit.removesuffix('.service')
    state = _reservation_state(unit)
    if manifest.get('identity_invocation') != state['InvocationID']:
        raise ValueError('Temporary identity invocation changed')
    try:
        account = pwd.getpwnam(name)
    except KeyError:
        raise ValueError('Temporary identity cannot be resolved') from None
    ids = manifest['worker_uid'], manifest['worker_gid']
    if (not all(type(value) is int and 61184 <= value <= 65519 for value in ids)
            or ids[0] == manifest['uid'] or (account.pw_uid, account.pw_gid) != ids
            or _reservation_state(unit) != state):
        raise ValueError('Temporary identity allocation changed')


@contextmanager
def canonical_gate():
    """Maintenance inspection under the existing anchor; never create/clear it."""
    import fcntl
    from .lvs_storage_thermal_runtime import STATE
    from .lvs_storage_thermal_recovery import anchor_path,read_state,HEADER
    from .lvs_storage_thermal_system import owned_path
    marker=STATE/'storage_thermal_recovery_required.json';anchor=anchor_path(marker);fd=None
    try:
        if anchor.exists()or anchor.is_symlink():
            owned_path(anchor);fd=os.open(anchor,os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW)
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            actual=os.fstat(fd);named=anchor.lstat()
            if actual.st_nlink!=1 or (actual.st_dev,actual.st_ino)!=(named.st_dev,named.st_ino)or os.pread(fd,len(HEADER)+1,0)!=HEADER:raise ValueError('Canonical anchor identity invalid')
            owned_path(marker)
            if read_state(marker)['state']!='CLEAN':raise ValueError('Unresolved canonical ARMED obligation')
        elif marker.exists()or marker.is_symlink():raise ValueError('Orphan canonical journal')
        yield
    finally:
        if fd is not None:os.close(fd)


def bootstrap(root,approved):
    """Entry from ROOT_STAGER only, using a fully protected approved snapshot."""
    from .lvs_storage_thermal_system import owned_path
    from .lvs_source_provenance import _source_snapshot
    from .lvs_storage_thermal_recovery import blocker
    import fcntl
    root=owned_path(Path(root),directory=True);m=json.loads((root/'manifest.json').read_text())
    if digest(root/'manifest.json')!=approved or _source_snapshot(root/'runtime')[0]!=m['source']:raise ValueError('source approval differs')
    p=json.loads((root/'preparation.json').read_text())
    if p.get('source')!=m['source']or p.get('fio_sha256')!=m['files']['runtime/build/fio']or (m.get('backend')or{}).get('fio_version')!='fio-3.42':raise ValueError('approved build/tool version evidence mismatch')
    for name in ('storage_thermal_guard.c','storage_thermal_launch.c','storage_thermal_confidential.c'):
        if (p.get('native_sources')or{}).get(name)!=m['files']['runtime/native/'+name]:raise ValueError('native build/source provenance mismatch')
    if pwd.getpwuid(m['uid']).pw_gid!=m['gid']:raise ValueError('operator group differs')
    if Path('/proc/1/comm').read_text().strip()!='systemd':raise ValueError('native systemd required')
    if not Path('/sys/fs/cgroup/cgroup.controllers').is_file():raise ValueError('On-demand cleanup qualification requires unified cgroup v2')
    if os.readlink('/proc/self/ns/mnt')!=os.readlink('/proc/1/ns/mnt'):raise ValueError('native mount namespace required')
    for p in root.rglob('*'):
        if p.is_dir():p.chmod(0o755)
    # Same global order as legacy retirement/installer: install -> startup ->
    # canonical anchor. Never let a migration race the ownership conflict check.
    from .lvs_storage_thermal_runtime import STATE
    if not STATE.exists():
        owned_path(STATE.parent, directory=True)
        try:
            STATE.mkdir(mode=0o755)
        except FileExistsError:
            pass  # A concurrent first use may have created the canonical directory.
        else:
            STATE.chmod(0o755)
    owned_path(STATE,directory=True)
    install=os.open(STATE/'install.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW|os.O_CLOEXEC,0o600)
    lock=None
    try:
        owned_path(STATE/'install.lock');fcntl.flock(install,fcntl.LOCK_EX|fcntl.LOCK_NB)
        lock=os.open(BASE/'startup.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW|os.O_CLOEXEC,0o600)
        owned_path(BASE/'startup.lock');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        uid=m['uid']
        # Existing installed or transient deployments are never stopped/overwritten.
        from .lvs_storage_thermal_runtime import endpoint,STATE,SOCKET_ROOT
        record=STATE/f'installation-{uid}.json'
        if record.exists()or record.is_symlink():
            from .lvs_storage_thermal_migration import retired_record
            try:
                retired_record(uid)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise RetirementBootstrapRefused(LEGACY_BLOCK + ': ' + str(exc)) from exc
        try:
            verify_legacy_units()
        except ValueError as exc:
            raise RetirementBootstrapRefused(str(exc)) from exc
        target = endpoint(uid)
        if target.exists() or target.is_symlink() or systemctl('is-active',f'lvs-thermal-demand-{uid}.service',check=False)not in ('inactive','failed','unknown',''):
            raise ValueError('Existing installed/runtime ownership conflicts; migration requires separate review')
        if not SOCKET_ROOT.exists():
            SOCKET_ROOT.mkdir(mode=0o755);SOCKET_ROOT.chmod(0o755)
        owned_path(SOCKET_ROOT,directory=True)
        if SOCKET_ROOT.stat().st_mode&0o555!=0o555:raise ValueError('Runtime directory is not traversable; existing permissions are not repaired automatically')
        if blocker(STATE/'storage_thermal_recovery_required.json'):raise ValueError('Canonical recovery blocks startup')
        gate=canonical_gate();gate.__enter__()
        try:
            return _launch(root,m)
        finally:gate.__exit__(None,None,None)
    finally:
        if lock is not None:os.close(lock)
        os.close(install)


def _launch(root,m):
    """Caller holds startup serialization and canonical maintenance authority."""
    uid=m['uid']
    m.update(runtime_mode=MODE,identity_unit='lvs-ta-'+uuid4().hex[:16]+'.service',unit='lvs-thermal-demand-'+str(uid)+'.service')
    reserved = False
    def mark_reserved():
        nonlocal reserved
        reserved = True
    try:
        worker_uid, worker_gid = identity(root, m, reserved=mark_reserved)
        m.update(worker_uid=worker_uid, worker_gid=worker_gid)
        cleanup = _qualify_runtime(root, m)
        command = [tool('systemd-run'),'--quiet','--collect','--unit='+m['unit'],'--property=Type=exec','--property=KillMode=control-group',
            '--property=TimeoutStopSec=20','--property=UMask=0077','--property=Requires='+m['identity_unit'],'--property=BindsTo='+m['identity_unit'],'--property=After='+m['identity_unit'],
            '--property=ExecStopPost='+cleanup,tool('python3'),'-I','-B',str(root/'launch.py'),'--serve-integrated']
    except BaseException:
        if reserved:
            try:
                _release_before_supervisor(m)
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                raise ValueError('Temporary identity retained because startup cleanup could not be verified: ' + str(exc)) from exc
        raise
    # Once submitted, systemd may have accepted the service even if the caller
    # times out. Only the supervisor's ExecStopPost may release the reservation.
    subprocess.run(command,check=True,capture_output=True,env=ENV,timeout=30)
    return dict(status='STARTED',root=str(root),source=m['source'],unit=m['unit'],worker_uid=worker_uid,worker_gid=worker_gid)


def _release_before_supervisor(manifest):
    """Release only a proved, process-free reservation before handoff."""
    from .lvs_storage_thermal_runtime import endpoint
    target = endpoint(manifest['uid'])
    if (target.exists() or target.is_symlink()
            or systemctl('show',manifest['unit'],'--property=LoadState','--value',check=False) != 'not-found'):
        raise ValueError('Supervisor or endpoint ownership is uncertain')
    unit = manifest['identity_unit']
    name = unit.removesuffix('.service')
    observed = _reservation_state(unit)
    if 'identity_invocation' in manifest and manifest['identity_invocation'] != observed['InvocationID']:
        raise ValueError('Temporary identity invocation changed')
    try:
        account = pwd.getpwnam(name)
    except KeyError as exc:
        raise ValueError('Temporary identity cannot be resolved') from exc
    if not all(61184 <= value <= 65519 for value in (account.pw_uid, account.pw_gid)) or (
            'worker_uid' in manifest and (account.pw_uid, account.pw_gid) !=
            (manifest['worker_uid'], manifest['worker_gid'])):
        raise ValueError('Temporary identity allocation changed')
    # A qualification child may have used this identity in the bootstrap's
    # cgroup, outside the reservation unit.
    for process in Path('/proc').iterdir():
        if not process.name.isdecimal():
            continue
        try:
            status = (process / 'status').read_text(errors='replace')
        except (FileNotFoundError, ProcessLookupError):
            continue
        ids = {line.partition(':')[0]: line.partition(':')[2].split()
               for line in status.splitlines() if line.startswith(('Uid:', 'Gid:', 'Groups:'))}
        if 'Uid' not in ids or 'Gid' not in ids:
            raise ValueError('Process credentials could not be verified')
        if (str(account.pw_uid) in ids['Uid'] or str(account.pw_gid) in ids['Gid'] + ids.get('Groups', [])):
            raise ValueError('A process still uses the reserved identity')
    if _reservation_state(unit) != observed:
        raise ValueError('Temporary identity changed during cleanup inspection')
    if (target.exists() or target.is_symlink()
            or systemctl('show',manifest['unit'],'--property=LoadState','--value',check=False) != 'not-found'):
        raise ValueError('Supervisor or endpoint appeared during cleanup inspection')
    systemctl('stop', unit)


def _qualify_runtime(root, m):
    m['files']['identity.json']=digest(root/'identity.json')
    (root/'runtime/build/fio').chmod(0o711)
    (root/'runtime/build/storage_thermal_guard').chmod(0o755)
    (root/'runtime/build/storage_thermal_confidential.so').chmod(0o755)
    (root/'manifest.json').write_text(json.dumps(m));(root/'manifest.json').chmod(0o644)
    hashes=dict(m['files'],**{'manifest.json':digest(root/'manifest.json')})
    (root/'SHA256SUMS').write_text(''.join(h+'  '+n+'\n'for n,h in sorted(hashes.items())))
    from .lvs_storage_thermal_backend import capability
    proof=capability(str(root/'runtime/build/fio'),str(root/'runtime/build/storage_thermal_guard'),
                     uid=m['worker_uid'],gid=m['worker_gid'])
    confidentiality = proof.get('postexec_confidentiality') or {}
    if proof.get('status') != 'available' or confidentiality.get('status') != 'verified':
        detail = confidentiality.get('reason') or '; '.join(proof.get('reasons', ()))
        raise ValueError('Temporary worker protection not verified: ' + detail)
    verify_identity(m)
    # Manifest authority reflects the actual dynamic worker, never its creator.
    m['backend']=proof;(root/'manifest.json').write_text(json.dumps(m))
    hashes['manifest.json']=digest(root/'manifest.json');(root/'SHA256SUMS').write_text(''.join(h+'  '+n+'\n'for n,h in sorted(hashes.items())))
    return tool('python3')+' -I -B '+str(root/'launch.py')+' --cleanup-transient'

class Hold:
    """Liveness only. Closing it never supplies cleanup or journal authority."""
    def __init__(self, *, generation=None, source=None):
        from .lvs_storage_thermal_runtime import connect,send,receive,token
        self.connection=connect(15)
        try:
            self.connection.sendall(b'J');send(self.connection,dict(operation='hold'))
            value=receive(self.connection)
            if value.get('error') or not value.get('generation'):raise OSError('Temporary runtime hold refused')
            if generation is not None and (token(value['generation']) != generation or value.get('source') != source):
                raise OSError('Temporary runtime changed before hold')
            self.generation = value['generation']
            self.connection.setblocking(False)
        except BaseException:self.close();raise
    def close(self):
        if self.connection is not None:self.connection.close();self.connection=None

    def is_current(self):
        if self.connection is None:
            return False
        try:
            self.connection.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT)
        except BlockingIOError:
            return True
        except OSError:
            return False
        # EOF or unexpected data invalidates a hold that should remain quiet.
        return False


def start_and_hold(approved):
    from .lvs_storage_thermal_runtime import rpc
    started = start(approved)
    end=time.monotonic()+20
    while True:
        try:
            health=rpc('health')
            if (health.get('source') != approved['source'] or health.get('runtime_mode') != MODE
                    or health.get('root') != started.get('root')):
                raise ValueError('Temporary runtime source, mode or instance mismatch')
            from .lvs_storage_thermal_runtime import token
            return Hold(generation=token(health.get('generation')), source=approved['source'])
        except OSError:
            if time.monotonic()>=end:raise
            time.sleep(.1)


def cleanup(root,manifest):
    """Called by transient ExecStopPost; uncertainty retains runtime and UID lease."""
    from .lvs_storage_thermal_system import owned_path
    from .lvs_storage_thermal_recovery import blocker
    from .lvs_storage_thermal_runtime import STATE
    import shutil,errno
    root=owned_path(Path(root),directory=True)
    if root.parent!=BASE or manifest.get('runtime_mode')!=MODE:raise ValueError('not a temporary runtime')
    with canonical_gate():
        return _cleanup_quiescent(root,manifest)


def _cleanup_quiescent(root,manifest):
    import shutil,errno
    group=systemctl('show',manifest['unit'],'--property=ControlGroup','--value')
    if not group.startswith('/')or '..'in Path(group).parts:raise ValueError('unknown service group')
    procs={int(x)for x in (Path('/sys/fs/cgroup')/group.lstrip('/')/'cgroup.procs').read_text().split()}
    if procs-{os.getpid()}:raise ValueError('owned service processes remain; retain temporary runtime')
    verify_identity(manifest)
    from .lvs_storage_thermal_runtime import endpoint
    target=endpoint(manifest['uid'])
    if target.exists():
        before=target.lstat()
        if not stat.S_ISSOCK(before.st_mode)or before.st_uid!=0:raise ValueError('Untrusted stale endpoint')
        probe=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);probe.settimeout(1)
        try:
            try:probe.connect(str(target))
            except OSError as exc:
                if exc.errno!=errno.ECONNREFUSED:raise
            else:raise ValueError('Live endpoint cannot be cleaned')
        finally:probe.close()
        after=target.lstat()
        if (before.st_dev,before.st_ino)!=(after.st_dev,after.st_ino):raise ValueError('Endpoint changed')
        target.unlink()
    # After= orders identity stop after this unit's stop. Waiting here would
    # deadlock ExecStopPost against its own ordering dependency.
    systemctl('--no-block','stop',manifest['identity_unit'])
    shutil.rmtree(root)

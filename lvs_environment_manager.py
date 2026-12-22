#!/usr/bin/env python3
"""Numbered-menu LVS bootstrap/maintenance utility. Standard library only.

No LVS runtime import or native build occurs at startup. Runtime integrations run
only on request, in a validated target .venv subprocess. System package changes
require a separate reviewed native transaction; global pip is never used. This
file intentionally avoids modern typing syntax so an older
Python can explain the project's newer minimum and select another interpreter.
"""
import argparse
import datetime
import contextlib
import fcntl
import functools
import importlib.util
import hashlib
import json
import os
import platform
import re
import shlex
import shutil
import signal
import subprocess
import sys
import stat
import tempfile
from pathlib import Path
from uuid import uuid4

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from Modules.lvs_python_environment import PYTHON_GROUPS, python_policy, requirement_pins
from Modules.lvs_environment_ui import EnvironmentScreens, plain_text

MARKER = '.lvs-environment.json'
LOCK = '.lvs-environment-maintenance.lock'
OPERATION = '.lvs-environment-operation.json'
PROBE = '''import sys, os, platform, sysconfig, json, importlib.util
def available(name):
 try:
  module=__import__(name)
  if name=='ensurepip':module.version()
  return True
 except Exception:return False
print(json.dumps(dict(version=list(sys.version_info[:3]), executable=sys.executable,
 prefix=sys.prefix, base_prefix=getattr(sys,'base_prefix',sys.prefix),
 base_executable=getattr(sys,'_base_executable',sys.executable),
 architecture=platform.machine(), platform_tag=sysconfig.get_platform(),
 bits=__import__('struct').calcsize('P')*8,
 implementation=platform.python_implementation(), soabi=sysconfig.get_config_var('SOABI'),
 cache_tag=getattr(sys.implementation,'cache_tag',None),
 free_threaded=bool(sysconfig.get_config_var('Py_GIL_DISABLED')),
 venv=available('venv'), ensurepip=available('ensurepip'))))'''
PACKAGES = '''import importlib, importlib.metadata, json, sys
request=json.loads(sys.argv[1]); result={'packages':{},'imports':{}}
for name,expected in request['pins']:
 try:
  actual=importlib.metadata.version(name)
  result['packages'][name]={'installed':actual,'expected':expected,'matches':actual==expected}
 except importlib.metadata.PackageNotFoundError:
  result['packages'][name]={'installed':None,'expected':expected,'matches':False}
for name in request['imports']:
 try: importlib.import_module(name); result['imports'][name]={'importable':True}
 except Exception as e: result['imports'][name]={'importable':False,'error':str(e)}
print(json.dumps(result))'''

# This bridge is not imported by the bootstrap process. It reuses the uploader's
# exact readiness contract and does not read or print credential contents.
GOOGLE = '''import sys,json,dataclasses
from pathlib import Path
sys.path.insert(0,sys.argv[1]);sys.dont_write_bytecode=True
from Modules.lvs_settings import GlobalSettings
from Modules.lvs_google_drive_uploader import GoogleDriveUploader
path=Path('settings/global_settings.json')
raw=json.loads(path.read_text()) if path.exists() else {}
allowed={f.name for f in dataclasses.fields(GlobalSettings)}
settings=GlobalSettings(**{k:v for k,v in raw.items() if k in allowed})
print(json.dumps(GoogleDriveUploader(settings).readiness()))'''

THERMAL_CHECK = """import sys,json;sys.path.insert(0,sys.argv[1]);from Modules.lvs_storage_thermal_transient import platform_status;print(json.dumps(platform_status(),indent=2))"""

DEPENDENCIES = '''import sys,json,dataclasses
from pathlib import Path
sys.path.insert(0,sys.argv[1]);sys.dont_write_bytecode=True
from Modules.lvs_settings import GlobalSettings
from Modules.lvs_cli_compat import ValidationOrchestrator
from Modules.lvs_dependency_reports import DependencyReportManager
from Modules.lvs_google_drive_uploader import GoogleDriveUploader
path=Path('settings/global_settings.json')
raw=json.loads(path.read_text()) if path.exists() else {}
allowed={f.name for f in dataclasses.fields(GlobalSettings)}
settings=GlobalSettings(**{k:v for k,v in raw.items() if k in allowed})
settings.privileged_helper_enabled=False
settings.privileged_helper_prompt_for_sudo=False
manager=DependencyReportManager(settings,ValidationOrchestrator(settings),GoogleDriveUploader(settings).readiness)
result=manager.run_dependency_check(settings.results_dir)
print(result.summary_text)
print('Saved existing LVS dependency report: '+str(result.report_dir))'''

NATIVE = '''import sys,json,os,shutil,tempfile,datetime
from pathlib import Path
sys.path.insert(0,sys.argv[1]);sys.dont_write_bytecode=True
from Modules.lvs_native_helpers import NativeHelperRuntimeService,find_c_compiler
from Modules.lvs_cpu_architecture import native_cpu_helper_binary_name,normalize_cpu_architecture
from Modules.lvs_memory_architecture import native_memory_helper_binary_name
from Modules.lvs_native_binary_provenance import executable_snapshot
from Modules.lvs_source_provenance import collect_source_provenance
import platform
root=Path(sys.argv[1]);arch=normalize_cpu_architecture(platform.machine());compiler=find_c_compiler()
if arch not in ('arm64','x86_64'):raise RuntimeError('Native helper maintenance supports existing x86-64/AArch64 targets only')
if not compiler:raise RuntimeError('No existing LVS C compiler (gcc/cc) found; Python environment remains usable')
build=root/'build'
if build.is_symlink():raise RuntimeError('Refusing symlinked build directory')
build.mkdir(exist_ok=True)
runtime=NativeHelperRuntimeService(command_env=lambda:dict(os.environ))
source_identity=collect_source_provenance(root)['source']
with tempfile.TemporaryDirectory(prefix='environment-manager-',dir=str(build)) as tmp:
 for family,name in [('cpu',native_cpu_helper_binary_name(platform.machine())),('memory',native_memory_helper_binary_name(platform.machine()))]:
  candidate=Path(tmp)/name
  status=runtime.helper_status(cache_key=family,source=root/'native'/(family+'_stress_helper.c'),
   binary=candidate,compiler_path=lambda:compiler,reason_label=family,
   readiness_command=(lambda p:[p,'--mode','scalar','--print-resolved-mode']) if family=='cpu' else (lambda p:[p,'--help']))
  if not status.get('available') or not status.get('built'):raise RuntimeError(str(status))
  identity=executable_snapshot(candidate)
  expected='aarch64' if arch=='arm64' else 'x86_64'
  if identity.get('architecture')!=expected or identity.get('status')!='observed':raise RuntimeError('Compiled helper identity failed: '+str(identity))
  if collect_source_provenance(root)['source']!=source_identity:raise RuntimeError('Source changed during helper compilation; no readiness claim')
  final=build/name;backup=None
  if final.exists() or final.is_symlink():
   if final.is_symlink() or executable_snapshot(final).get('status')!='observed':raise RuntimeError('Refusing to replace unrelated/non-ELF helper path: '+str(final))
   backup=build/(name+'.backup-'+datetime.datetime.now().strftime('%Y%m%dT%H%M%S%f'))
   final.rename(backup);print('Previous helper retained: '+str(backup))
  try:os.replace(str(candidate),str(final))
  except BaseException:
   if backup is not None and not final.exists():backup.rename(final)
   raise
  final_identity=executable_snapshot(final)
  if final_identity.get('sha256')!=identity.get('sha256'):raise RuntimeError('Published helper identity changed')
  print(json.dumps(dict(family=family,build=status,identity=final_identity,source=source_identity)))
print('Build/query readiness only; no workload or physical ISA acceptance claimed')'''


class EnvironmentError(RuntimeError):
    pass


class EnvironmentProcessError(EnvironmentError):
    cleanup_unconfirmed = True


def run_managed_command(args, **kwargs):
    """Cancel the entire owned command group before recovering environment paths."""
    timeout = kwargs.pop('timeout', 60)
    process = subprocess.Popen(args, start_new_session=True, **kwargs)
    try:
        stdout, stderr = process.communicate(timeout=timeout)
        return subprocess.CompletedProcess(args, process.returncode, stdout, stderr)
    except BaseException:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError as error:
            raise EnvironmentProcessError('Cannot terminate installer process group: ' + str(error))
        try:
            process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            raise EnvironmentProcessError('Command group termination could not be confirmed; inspect processes before restoring an environment')
        raise


def maintenance_operation(function):
    @functools.wraps(function)
    def locked(self, *args, **kwargs):
        with self.maintenance_lock():
            return function(self, *args, **kwargs)
    return locked


def normalized_arch(value):
    value = value.lower()
    return {'amd64': 'x86_64', 'aarch64': 'arm64'}.get(value, value)


def system_environment(os_release='/etc/os-release'):
    data = {}
    try:
        for line in Path(os_release).read_text(encoding='utf-8').splitlines():
            if '=' in line and not line.startswith('#'):
                key, value = line.split('=', 1)
                words = shlex.split(value)
                data[key] = words[0] if len(words) == 1 else value
    except (OSError, ValueError):
        pass
    managers = [name for name in ('apt-get', 'dnf', 'rpm-ostree', 'bootc', 'pacman', 'zypper', 'apk') if shutil.which(name)]
    immutable = (Path('/run/ostree-booted').exists() or 'bazzite' in data.get('ID', '').lower()
                 or bool(data.get('OSTREE_VERSION')))
    return {'distribution': data, 'system': platform.system(), 'architecture': platform.machine(), 'kernel': platform.release(),
            'package_managers': managers, 'immutable_or_image_based': immutable,
            'image_tools_present': [name for name in managers if name in ('rpm-ostree', 'bootc')],
            'system_package_action': 'guidance only; no automatic installation',
            'provider_resolution': 'Use Check system readiness for read-only provider resolution. package_managers lists PATH matches only.'}


def machine_identity():
    try:
        return hashlib.sha256(Path('/etc/machine-id').read_bytes().strip()).hexdigest()
    except OSError:
        return 'hostname:' + platform.node()


def interpreter_abi(info):
    return {key: info.get(key) for key in ('implementation', 'soabi', 'cache_tag', 'bits', 'free_threaded')}


def executable_digest(path):
    try:
        path=Path(path)
        if path.stat().st_size > 128 * 1024 * 1024:return None
        digest=hashlib.sha256()
        with path.open('rb') as handle:
            for chunk in iter(lambda:handle.read(1024*1024), b''):digest.update(chunk)
        return digest.hexdigest()
    except OSError:return None


class EnvironmentManager:
    def __init__(self, root=None, runner=None, ask=input, output=print, selected=None, wheelhouse=None, screens=None):
        self.root = Path(root or Path(__file__).resolve().parent).resolve()
        self.venv = self.root / '.venv'
        self.python = self.venv / 'bin/python'
        self.runner = runner or run_managed_command
        self.ask = ask
        self.output = output
        self.selected = str(selected) if selected else None
        self.wheelhouse = Path(wheelhouse).expanduser().resolve() if wheelhouse else None
        self._lock_fd = None
        self._rebuilding = False
        self.screens=screens or EnvironmentScreens(ask=lambda prompt:self.ask(prompt),output=output)
        self._ui_mode=False
        self._technical_output=[]
        self._operation_log=[]

    @contextlib.contextmanager
    def maintenance_lock(self):
        """Stable inode, separate from the runtime lock; never unlink on exit."""
        if self._lock_fd is not None:
            yield
            return
        path = self.root / LOCK
        fd = os.open(str(path), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise EnvironmentError('Refusing an unrelated maintenance lock path')
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise EnvironmentError('Another environment maintenance operation is active; wait and retry. External pip/LVS must also be stopped.')
            content = os.read(fd, 4096)
            if content and not content.startswith(b'LVS environment maintenance\n'):
                raise EnvironmentError('Refusing an unrelated maintenance lock file')
            os.lseek(fd, 0, os.SEEK_SET)
            os.ftruncate(fd, 0)
            os.write(fd, ('LVS environment maintenance\nPID={}\n'.format(os.getpid())).encode())
            self._lock_fd = fd
            yield
        finally:
            self._lock_fd = None
            # Closing, rather than LOCK_UN, preserves an inherited installer's
            # lease if the manager dies while that installer is still running.
            os.close(fd)

    def operation_record(self):
        path = self.root / OPERATION
        if not path.exists() and not path.is_symlink():
            return {}
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
            raise EnvironmentError('Invalid maintenance operation record; preserve it and resolve manually')
        value = json.loads(path.read_text(encoding='utf-8'))
        if (not isinstance(value, dict) or not isinstance(value.get('root'),str)
                or value.get('kind') != 'lvs_environment_operation'
                or value.get('operation') not in ('rebuild','synchronize','tools')
                or value.get('status') not in ('running','completed','failed','restored','cleanup_unconfirmed')
                or not isinstance(value.get('groups'),list)
                or any(not isinstance(g,str) or g not in PYTHON_GROUPS for g in value['groups'])):
            raise EnvironmentError('Unrecognized maintenance operation record; preserve it and resolve manually')
        return value

    def save_operation(self, value):
        value = dict(value, root=str(self.root), kind='lvs_environment_operation', version=1, updated_at=datetime.datetime.now().isoformat())
        fd, name = tempfile.mkstemp(prefix=OPERATION + '.', dir=str(self.root))
        try:
            with os.fdopen(fd, 'w') as handle:
                json.dump(value, handle, indent=2);handle.flush();os.fsync(handle.fileno())
            os.replace(name, str(self.root / OPERATION))
            directory=os.open(str(self.root),os.O_RDONLY|os.O_DIRECTORY)
            try:os.fsync(directory)
            finally:os.close(directory)
        finally:
            if os.path.exists(name):os.unlink(name)

    def check_pending_operation(self):
        record = self.operation_record()
        if record and record['root']!=str(self.root) and record['status'] in ('running','cleanup_unconfirmed'):
            raise EnvironmentError('Unresolved operation belongs to another project path. Retain its evidence and resolve manually before maintenance.')
        if record.get('status') == 'cleanup_unconfirmed':
            raise EnvironmentError('Previous installer cleanup is unconfirmed. Retain all environments/backups, stop installer processes and resolve the operation record manually before maintenance.')
        if record.get('operation') == 'rebuild' and record.get('status') == 'running':
            raise EnvironmentError('Previous rebuild was interrupted; use guided inspection/recovery before changing .venv')
        return record

    @staticmethod
    def path_identity(path):
        if path.is_symlink():return None
        try:
            s=path.stat()
            return [s.st_dev,s.st_ino] if stat.S_ISDIR(s.st_mode) else None
        except FileNotFoundError:return None

    def command(self, args, timeout=60, capture=True):
        env = {k: v for k, v in os.environ.items() if not k.startswith('PIP_')
               and k not in ('PYTHONHOME', 'PYTHONPATH', 'VIRTUAL_ENV')}
        env.update(PIP_CONFIG_FILE=os.devnull, PYTHONDONTWRITEBYTECODE='1')
        args = [str(a) for a in args]
        if len(args) > 1 and args[1] == '-I':
            args.insert(1, '-B')
        kwargs = dict(cwd=str(self.root), env=env, timeout=timeout, universal_newlines=True)
        if self._lock_fd is not None and self.runner is run_managed_command:
            kwargs['pass_fds'] = (self._lock_fd,)
        if capture:
            kwargs.update(stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            result=self.runner([str(a) for a in args], **kwargs)
            if self._ui_mode and result.stdout:
                self._technical_output.append('Command output: '+args[0]+'\n'+str(result.stdout))
            return result
        except (OSError, subprocess.TimeoutExpired) as error:
            raise EnvironmentError('Command unavailable or timed out: {}: {}'.format(args[0], error))

    def checked(self, args, timeout=60, capture=True):
        result = self.command(args, timeout, capture)
        if result.returncode:
            raise EnvironmentError('Command failed (exit {}): {}\n{}'.format(
                result.returncode, ' '.join(str(a) for a in args[:5]), (result.stdout or '')[-5000:]))
        return result

    def probe(self, executable):
        try:
            result = self.checked([executable, '-I', '-c', PROBE], timeout=8)
            value = json.loads(result.stdout)
            if not isinstance(value, dict) or len(value['version']) != 3:
                raise ValueError('invalid interpreter response')
            return value
        except (EnvironmentError, ValueError, KeyError) as error:
            return {'error': str(error)}

    def candidates(self):
        policy = python_policy(self.root)
        tested = 'python{}.{}'.format(*policy['tested'])
        names = [tested, getattr(sys, '_base_executable', sys.executable), 'python3']
        for directory in os.environ.get('PATH', '').split(os.pathsep):
            if directory:
                try:
                    names += [str(p) for p in sorted(Path(directory).glob('python3.*')) if re.fullmatch(r'python3\.\d+', p.name)]
                except OSError:
                    pass
        result, seen = [], set()
        for name in names:
            found = shutil.which(name)
            if not found:
                continue
            resolved = str(Path(found).resolve())
            if resolved in seen:
                continue
            seen.add(resolved)
            info = self.probe(resolved)
            result.append({'path': resolved, 'details': info})
            if len(result) >= 32:
                break
        return result

    def selected_python(self, state=None, candidates=None):
        policy = python_policy(self.root)
        selected = self.selected
        if selected is None:
            existing = self.inspect() if state is None else state
            if existing['valid']:
                selected = existing['interpreter']['base_executable']
            else:
                compatible = [item for item in (self.candidates() if candidates is None else candidates)
                              if self.compatible_base(item['details'], policy)]
                # Prefer working venv support. Keep a usable base without it in
                # the report so setup can explain the missing prerequisite.
                usable = [item for item in compatible
                          if item['details'].get('venv') and item['details'].get('ensurepip')]
                if usable or compatible:
                    selected = (usable or compatible)[0]['path']
        if not selected:
            raise EnvironmentError('Install Python {}.{} or newer; tested {}.{}'.format(
                *(policy['minimum'] + policy['tested'])))
        info = self.probe(selected)
        if 'error' in info or tuple(info['version'][:2]) < policy['minimum']:
            raise EnvironmentError('Selected interpreter does not meet project minimum: ' + str(info))
        if info['prefix'] != info['base_prefix']:
            raise EnvironmentError('Select a base interpreter, not another virtual environment')
        if normalized_arch(info['architecture']) != normalized_arch(platform.machine()):
            raise EnvironmentError('Selected interpreter architecture differs from this machine')
        return selected, info

    @staticmethod
    def compatible_base(info, policy):
        return ('error' not in info and tuple(info['version'][:2]) >= policy['minimum']
                and info.get('prefix') == info.get('base_prefix')
                and normalized_arch(info['architecture']) == normalized_arch(platform.machine()))

    def inspect(self):
        result = {'path': str(self.venv), 'valid': False, 'issues': [], 'warnings': [], 'pip': False}
        result['retained_environments'] = sorted(str(p) for pattern in ('.venv.backup-*', '.venv.failed-*') for p in self.root.glob(pattern))
        try:
            result['maintenance'] = self.operation_record()
        except (EnvironmentError, ValueError, OSError) as error:
            result['issues'].append(str(error))
            result['maintenance_error']=str(error)
        cfg = self.venv / 'pyvenv.cfg'
        if self.venv.is_symlink():
            result['issues'].append('.venv is a symlink; refusing maintenance through it')
            return result
        if not self.venv.exists():
            result['issues'].append('.venv is absent')
            return result
        if not self.venv.is_dir() or not cfg.is_file() or cfg.is_symlink():
            result['issues'].append('Existing path is not a recognized venv; preserve it and resolve manually')
            return result
        fields = {}
        try:
            cfg_text = cfg.read_text(encoding='utf-8')
        except (OSError, UnicodeError) as error:
            result['issues'].append('Unreadable venv configuration: ' + str(error))
            return result
        for line in cfg_text.splitlines():
            if '=' in line:
                key, value = line.split('=', 1)
                fields[key.strip()] = value.strip()
        result['configuration'] = fields
        if fields.get('include-system-site-packages', '').lower() != 'false':
            result['issues'].append('System site packages are enabled or isolation is unconfirmed; rebuild a self-contained venv')
        info = self.probe(self.python)
        result['interpreter'] = info
        if 'error' in info:
            result['issues'].append('Venv interpreter is missing, stale, incompatible, or not executable: ' + info['error'])
            return result
        if Path(info['prefix']).resolve() != self.venv or info['prefix'] == info['base_prefix']:
            result['issues'].append('Interpreter is not isolated at the intended .venv path')
        if tuple(info['version'][:2]) < python_policy(self.root)['minimum']:
            result['issues'].append('Venv Python is below project minimum')
        if not Path(info['base_executable']).exists():
            result['issues'].append('Base interpreter no longer exists')
        else:
            base = self.probe(info['base_executable'])
            if 'error' in base:
                result['issues'].append('Base interpreter cannot be verified: ' + base['error'])
            elif (base['version'][:2] != info['version'][:2] or interpreter_abi(base) != interpreter_abi(info)):
                result['issues'].append('Base interpreter and environment Python/ABI differ; rebuild')
        if fields.get('home') and not Path(fields['home']).exists():
            result['issues'].append('pyvenv.cfg home is stale')
        recorded_version = fields.get('version', '').split('.')[:2]
        if recorded_version and recorded_version != [str(x) for x in info['version'][:2]]:
            result['issues'].append('Python minor version changed since environment creation')
        if normalized_arch(info['architecture']) != normalized_arch(platform.machine()):
            result['issues'].append('Environment architecture differs from this machine')
        if fields.get('command'):
            # CPython writes an unquoted absolute destination here, including
            # spaces or shell metacharacters. It is descriptive text, not a
            # shell command. Recognize that literal suffix before considering
            # producers that do quote their final argument. Never execute it.
            command = fields['command']
            if not command.endswith(' ' + str(self.venv)):
                try:
                    words = shlex.split(command)
                except ValueError:
                    words = []
                    result['issues'].append('Malformed creation command in pyvenv.cfg')
                if words and Path(words[-1]).resolve() != self.venv:
                    result['issues'].append('Creation path differs: relocated environment requires rebuild')
        pip_script = self.venv / 'bin/pip'
        if pip_script.is_file():
            try:
                with pip_script.open(encoding='utf-8') as handle:
                    first = handle.readline().strip()
                if first.startswith('#!') and '/.venv/' in first and str(self.venv) not in first:
                    result['issues'].append('Installed pip script has a stale environment shebang')
            except (OSError, UnicodeError) as error:
                result['issues'].append('Unreadable pip script: ' + str(error))
        marker = self.venv / MARKER
        if marker.exists() or marker.is_symlink():
            try:
                if marker.is_symlink():
                    raise ValueError('marker is a symlink')
                recorded = json.loads(marker.read_text(encoding='utf-8'))
                if not isinstance(recorded, dict):
                    raise ValueError('marker must be an object')
            except (OSError, ValueError) as error:
                result['issues'].append('Invalid environment marker: ' + str(error))
                recorded = {}
            result['recorded_environment'] = recorded
            for key, actual in [('root', str(self.root)), ('architecture', normalized_arch(platform.machine())),
                                ('machine_id', machine_identity())]:
                if recorded.get(key) != actual:
                    result['issues'].append('Recorded {} differs; rebuild for the current machine/OS'.format(key))
            old_os=recorded.get('os', {});current_os=system_environment()['distribution']
            if not isinstance(old_os,dict) or any(old_os.get(k) != current_os.get(k) for k in ('ID','VARIANT_ID')):
                result['issues'].append('Recorded os distribution differs; rebuild for the current machine/OS')
            elif old_os != current_os:
                result['warnings'].append('OS release metadata changed; verify imports and pip consistency before reuse')
            version=recorded.get('python_version')
            if not isinstance(version,list) or len(version)!=3 or any(type(v) is not int for v in version):
                result['issues'].append('Invalid recorded Python version')
            elif version[:2] != info['version'][:2]:
                result['issues'].append('Recorded Python minor version differs; rebuild instead of reusing site-packages')
            elif version != info['version']:
                result['warnings'].append('Python patch update detected; verify installed packages, no rebuild required by version alone')
            old_base=recorded.get('base_executable')
            if not isinstance(old_base,str) or Path(old_base).resolve() != Path(info['base_executable']).resolve():
                result['issues'].append('Recorded base interpreter changed; select a compatible interpreter and rebuild')
            if 'abi' in recorded and recorded['abi'] != interpreter_abi(info):
                result['issues'].append('Recorded Python ABI differs; rebuild')
            elif 'abi' not in recorded:
                result['warnings'].append('Legacy marker has no historical ABI identity; current ABI and package checks remain authoritative')
            old_digest=recorded.get('base_sha256')
            if old_digest and old_digest != executable_digest(info['base_executable']):
                result['warnings'].append('Base executable bytes changed; verify package imports and pip consistency; compatible patch replacements may be reused')
            optional=recorded.get('optional_groups',[])
            if not isinstance(optional,list) or any(not isinstance(v,str) or v not in PYTHON_GROUPS for v in optional):
                result['issues'].append('Invalid optional dependency metadata; preserve the record for recovery')
        else:
            result['warnings'].append('Unmarked environment: historical machine/OS provenance is unknown; rebuild after transfer')
        result['valid'] = not result['issues']
        if result['valid']:
            try:
                result['pip'] = self.command([self.python, '-I', '-m', 'pip', '--version']).returncode == 0
            except EnvironmentError as error:
                result['pip_error'] = str(error)
        return result

    def groups(self, state=None, optional_packages=None):
        selected = ['baseline']
        state = self.inspect() if state is None else state
        recorded = state.get('recorded_environment', {})
        marker = self.venv / MARKER
        if not recorded and not self.venv.is_symlink() and marker.is_file() and not marker.is_symlink():
            try:
                candidate = json.loads(marker.read_text(encoding='utf-8'))
                if isinstance(candidate, dict):
                    recorded = candidate
            except (OSError, ValueError):
                pass
        optional=recorded.get('optional_groups', [])
        for group in optional if isinstance(optional,list) else []:
            if isinstance(group, str) and group in PYTHON_GROUPS and group not in selected:
                selected.append(group)
        pending=state.get('maintenance',{})
        for group in pending.get('groups',[]) if isinstance(pending.get('groups',[]),list) else []:
            if group in PYTHON_GROUPS and group not in selected:selected.append(group)
        if 'google' not in selected:
            if state['valid'] and optional_packages is None:
                try:
                    optional_packages = self.packages('google')
                except (EnvironmentError, ValueError):
                    optional_packages = {}
            installed = (optional_packages or {}).get('packages', {})
            recognized = installed and all(v['installed'] is not None for v in installed.values())
            if recognized or (not state['valid'] and self.legacy_google_metadata()):
                selected.append('google')
        return selected

    def legacy_google_metadata(self):
        """Carry forward complete package intent without importing from a broken venv."""
        config = self.venv / 'pyvenv.cfg'
        if self.venv.is_symlink() or config.is_symlink() or not config.is_file():
            return False
        try:
            pins = requirement_pins(self.root, 'google')
        except (OSError, ValueError):
            return False
        names = [re.sub(r'[-_.]+', '_', name.lower()) for name, _ in pins]
        for lib in ('lib', 'lib64'):
            for site in (self.venv / lib).glob('python[0-9]*/site-packages'):
                try:
                    if self.venv not in site.resolve().parents:
                        continue
                except (OSError, RuntimeError):
                    continue
                if names and all(any(dist.is_dir() and not dist.is_symlink() and (dist / 'METADATA').is_file()
                                     for dist in site.glob(name + '-*.dist-info')) for name in names):
                    return True
        return False

    def packages(self, group):
        request = {'pins': requirement_pins(self.root, group), 'imports': PYTHON_GROUPS[group]['imports']}
        result = self.checked([self.python, '-I', '-c', PACKAGES, json.dumps(request)], timeout=30)
        return json.loads(result.stdout)

    def require_environment(self):
        state = self.inspect()
        if not state['valid']:
            raise EnvironmentError('Create/repair or explicitly rebuild first: ' + '; '.join(state['issues']))
        return state

    def pip_command(self, arguments):
        return [self.python, '-I', '-m', 'pip', '--require-virtualenv', '--disable-pip-version-check', '--no-cache-dir', *arguments]

    @maintenance_operation
    def write_marker(self, groups):
        if not self._rebuilding:self.check_pending_operation()
        info = self.require_environment()['interpreter']
        payload = {'root': str(self.root), 'architecture': normalized_arch(platform.machine()),
                   'os': system_environment()['distribution'], 'base_executable': info['base_executable'],
                   'python_version': info['version'], 'abi': interpreter_abi(info),
                   'base_sha256':executable_digest(info['base_executable']),
                   'machine_id': machine_identity(), 'optional_groups': [g for g in groups if g != 'baseline']}
        fd,name=tempfile.mkstemp(prefix=MARKER+'.',dir=str(self.venv))
        try:
            with os.fdopen(fd,'w') as handle:
                json.dump(payload,handle,indent=2);handle.flush();os.fsync(handle.fileno())
            os.replace(name,str(self.venv / MARKER))
            directory=os.open(str(self.venv),os.O_RDONLY|os.O_DIRECTORY)
            try:os.fsync(directory)
            finally:os.close(directory)
        finally:
            if os.path.exists(name):os.unlink(name)

    @maintenance_operation
    def install(self, groups):
        if not self._rebuilding:self.check_pending_operation()
        self.require_environment()
        if self.wheelhouse and not self.wheelhouse.is_dir():
            raise EnvironmentError('Local package directory does not exist: ' + str(self.wheelhouse))
        options = ['install', '--no-input', '--no-user']
        if self.wheelhouse:
            options += ['--no-index', '--find-links', str(self.wheelhouse)]
        for group in groups:
            options += ['-r', str(self.root / PYTHON_GROUPS[group]['requirements'])]
        if self._ui_mode:
            self.screens.write('Installing and checking Python packages…')
        self.output('Installing requirement pins using the environment interpreter; package resolution/downloads may take time.')
        self.checked(self.pip_command(options), timeout=900)
        self.checked(self.pip_command(['check']))
        self.verify_groups(groups)
        self.write_marker(groups)
        self.output('Synchronized and independently verified: ' + ', '.join(groups))

    def verify_groups(self, groups):
        for group in groups:
            check = self.packages(group)
            if not self.group_ready(check):
                raise EnvironmentError('Post-install package/import verification failed: ' + json.dumps(check))

    @maintenance_operation
    def synchronize_groups(self, groups, tools=False):
        self.check_pending_operation()
        record={'operation':'tools' if tools else 'synchronize','status':'running','groups':groups}
        self.save_operation(record)
        try:
            self.ensure_pip()
            if tools:
                self.checked(self.pip_command(['install','--no-user','--upgrade','pip','setuptools','wheel']),timeout=900)
                self.checked(self.pip_command(['check']))
                self.verify_groups(groups)
                self.write_marker(groups)
            else:self.install(groups)
        except BaseException as error:
            self.save_operation(dict(record,status='cleanup_unconfirmed' if getattr(error,'cleanup_unconfirmed',False) else 'failed',error=str(error),
                                     recovery='Installation may be partial. Stop external installers, inspect, and repeat pin synchronization after resolving the failure.'))
            raise
        self.save_operation(dict(record,status='completed'))

    def confirm(self, message, action='Continue with this operation'):
        message=re.sub(r'Free disk space: (\d+) bytes\.',lambda match:'Free disk space: {:.1f} GiB.'.format(int(match.group(1))/(1024.0**3)),message)
        return self.screens.confirm(message, action)

    def check_selected_matches(self, state):
        _, selected = self.selected_python()
        current = state['interpreter']
        if (selected['version'][:2] != current['version'][:2]
                or interpreter_abi(selected) != interpreter_abi(current)
                or Path(selected['base_executable']).resolve() != Path(current['base_executable']).resolve()):
            raise EnvironmentError('Selected base interpreter differs from .venv; use explicit rebuild')

    @maintenance_operation
    def ensure_pip(self):
        if not self._rebuilding:self.check_pending_operation()
        self.require_environment()
        if not self.command([self.python, '-I', '-m', 'pip', '--version']).returncode == 0:
            self.checked([self.python, '-I', '-m', 'ensurepip', '--upgrade'])

    @maintenance_operation
    def create_or_repair(self):
        self.check_pending_operation()
        if not self.confirm('Set up or repair this project’s Python environment and install the required package versions. '
                            'Existing project files and optional package selections are preserved. '
                            'Stop LVS and external installers first. An existing environment is updated in place; this is not a backup/rollback operation.',
                            'Set up or repair Python environment'):
            return False
        selected, info = self.selected_python()
        if not self.venv.exists() and not self.venv.is_symlink():
            return self.replace_environment(selected, self.groups())
        state = self.require_environment()
        self.check_selected_matches(state)
        self.synchronize_groups(self.groups())
        return True

    @maintenance_operation
    def sync(self, group=None):
        self.check_pending_operation()
        state = self.require_environment()
        self.check_selected_matches(state)
        groups = self.groups()
        if group and group not in groups:
            groups.append(group)
        if not self.confirm('Update installed Python packages for {} to the versions required by LVS. '
                            'This updates the existing environment in place; it does not create a rollback backup. '
                            'Project files, results and settings are preserved. Stop LVS and external installers first.'.format(', '.join(groups)),
                            'Update installed Python packages'):
            return False
        self.synchronize_groups(groups)
        return True

    def unique_backup(self, label):
        return self.root / ('.venv.' + label + '-' + datetime.datetime.now().strftime('%Y%m%dT%H%M%S%f') + '-' + uuid4().hex[:12])

    @maintenance_operation
    def replace_environment(self, selected, groups):
        self.check_pending_operation()
        support = self.probe(selected)
        if 'error' in support or not support.get('venv') or not support.get('ensurepip'):
            raise EnvironmentError('Selected Python lacks usable venv/ensurepip support; consult the distro/image Python provider. Existing environment was not moved.')
        # No temporary-path venv: installed scripts must name the final .venv.
        backup = None
        record={'operation':'rebuild','status':'running','groups':groups,'selected_python':str(selected),
                'old_identity':self.path_identity(self.venv)}
        if self.venv.exists() or self.venv.is_symlink():
            if self.venv.is_symlink() or not (self.venv / 'pyvenv.cfg').is_file() or (self.venv / 'pyvenv.cfg').is_symlink():
                raise EnvironmentError('Refusing to replace an unrelated/symlinked .venv path')
            backup = self.unique_backup('backup')
            record['backup']=str(backup)
        self.save_operation(record)
        if backup is not None:
            self.venv.rename(backup)
            self.output('Previous environment retained: ' + str(backup))
        self._rebuilding = True
        try:
            self.venv.mkdir(mode=0o700)
            record['new_identity']=self.path_identity(self.venv)
            self.save_operation(record)
            self.checked([selected, '-I', '-m', 'venv', str(self.venv)], timeout=180)
            self.require_environment()
            self.ensure_pip()
            self.install(groups)
        except BaseException as original_error:
            if getattr(original_error, 'cleanup_unconfirmed', False):
                self.save_operation(dict(record,status='cleanup_unconfirmed',error=str(original_error)))
                raise EnvironmentError('Installation process cleanup is unconfirmed; replacement left in place, previous backup retained at {}. Stop the processes before manual recovery.'.format(backup))
            try:
                if self.venv.exists() or self.venv.is_symlink():
                    failed = self.unique_backup('failed')
                    self.venv.rename(failed)
                    self.output('Partial replacement retained: ' + str(failed))
                if backup is not None:
                    backup.rename(self.venv)
                    restored=self.inspect()
                    self.output('Previous environment restored. Check system readiness before continuing.'
                                if restored['valid'] else
                                'Previous environment restored but still needs repair. Check system readiness.')
                    if restored['issues']:
                        self.output('Restored environment issues: ' + '; '.join(restored['issues']))
                self.save_operation(dict(record,status='restored' if backup is not None else 'failed',error=str(original_error)))
            except (OSError, EnvironmentError) as recovery_error:
                self.output('Recovery failed. Keep the saved environments and check system readiness before using LVS.')
                raise EnvironmentError('Recovery failed: {}. Previous backup: {}. Original error: {}'.format(
                    recovery_error, backup, original_error))
            raise
        finally:
            self._rebuilding = False
        self.save_operation(dict(record,status='completed'))
        return True

    @maintenance_operation
    def rebuild(self):
        self.check_pending_operation()
        selected, info = self.selected_python()
        groups = self.groups()
        if not self.confirm('Build a fresh Python environment at .venv using {}. Free disk space: {} bytes. '
                            'The previous environment will be saved as a backup; no backup is deleted. '
                            'Known optional packages are carried forward. Project files, results and settings are preserved. '
                            'Stop LVS and external installers first.'.format(selected, shutil.disk_usage(str(self.root)).free),
                            'Rebuild Python environment'):
            return False
        return self.replace_environment(selected, groups)

    def upgrade_tools(self):
        self.check_pending_operation()
        self.require_environment()
        if self.wheelhouse:
            raise EnvironmentError('Updating packaging tools requires the online package source. '
                                   'Use Advanced maintenance to select it.')
        if not self.confirm('Update pip, setuptools and wheel from the online package index. '
                            'LVS will verify its selected packages afterward. Stop LVS and other installers first.',
                            'Update Python installation tools'):
            return False
        if self._ui_mode:
            self.screens.write('Updating packaging tools and checking the environment…')
        with self.maintenance_lock():
            self.synchronize_groups(self.groups(), tools=True)
        return True

    def google_readiness(self):
        self.require_environment()
        result = {'python_dependencies': self.packages('google')}
        try:
            raw = self.checked([self.python, '-I', '-c', GOOGLE, str(self.root)], timeout=20)
            result['existing_uploader_readiness'] = json.loads(raw.stdout)
        except (EnvironmentError, ValueError) as error:
            result['existing_uploader_readiness'] = {'status': 'unavailable', 'error': str(error)}
        result['python_dependencies_installed'] = all(v['matches'] for v in result['python_dependencies']['packages'].values())
        result['python_modules_importable'] = all(v['importable'] for v in result['python_dependencies']['imports'].values())
        result['overall_uploader_readiness'] = (result['python_dependencies_installed'] and result['python_modules_importable']
                                                and result['existing_uploader_readiness'].get('ready') is True)
        result['limitations'] = 'Uploader readiness uses module discovery, credential-file presence, shared-drive configuration and DNS; it is not authenticated API/TLS/access verification.'
        return result

    def bridge(self, code, label):
        self.require_environment()
        if not self.confirm(label):
            return False
        if self._ui_mode:
            self.screens.write('Working…')
        with self.maintenance_lock():
            self.check_pending_operation()
            self.require_environment()
            self.checked([self.python, '-I', '-c', code, str(self.root)], timeout=600, capture=self._ui_mode)
        return True

    def thermal_operation(self, prepare=False, fio=None, approved_fio=None, approved_source=None):
        if prepare:
            with self.maintenance_lock():return self._thermal_operation(prepare,fio,approved_fio,approved_source)
        return self._thermal_operation(prepare,fio,approved_fio,approved_source)

    def _thermal_operation(self, prepare=False, fio=None, approved_fio=None, approved_source=None):
        self.require_environment()
        request = dict(prepare=prepare, fio=fio, approved_fio=approved_fio, approved_source=approved_source)
        if prepare:
            code = "import sys,json;from pathlib import Path;sys.path.insert(0,sys.argv[1]);from Modules.lvs_storage_thermal_installation import prepare_runtime;r=json.loads(sys.argv[2]);print(json.dumps(prepare_runtime(Path(r['fio']) if r['fio'] else None,r['approved_fio'],r['approved_source']),indent=2))"
        else:
            code = THERMAL_CHECK
        result = self.checked([self.python, '-I', '-B', '-c', code, str(self.root), json.dumps(request)], timeout=600)
        value = json.loads(result.stdout)
        self.screens.write('Thermal Assist: ' + value['status'])
        if prepare:
            self.screens.write('Prepared for independent administrator review; nothing privileged was installed.')
            for key in ('bundle', 'manifest_sha256', 'installer', 'installer_sha256'):
                self.screens.write(key + ': ' + str(value[key]))
            self.screens.write('Full approval and promotion instructions: build/thermal-runtime/approval.json')
        else:
            self.screens.write(value.get('reason', ''));self.screens.write(value.get('action', ''))
            smartctl = value.get('dependencies', {}).get('smartctl', {})
            if smartctl.get('detail'):
                self.screens.write(smartctl['detail'])
        return value

    def diagnostics(self):
        policy = python_policy(self.root)
        state = self.inspect()
        candidates = self.candidates()
        try:
            selected,selected_info = self.selected_python(state, candidates)
        except EnvironmentError as error:
            selected = {'unavailable': str(error)}
            selected_info={}
        report = {'contract_id': 'linux_validation_suite.environment_manager', 'contract_version': 1,
                  'kind': 'python_environment_inspection', 'scope': 'bootstrap_python_only_not_hardware_readiness',
                  'project_root': str(self.root), 'system': system_environment(), 'python_policy': policy,
                  'active_interpreter': sys.executable, 'active_version': list(sys.version_info[:3]),
                  'selected_interpreter': selected, 'environment': state,
                  'selected_interpreter_details':selected_info,
                  'free_disk_bytes': shutil.disk_usage(str(self.root)).free,
                  'selected_version_tested': selected_info.get('version',[])[:2] == list(policy['tested']),
                  'available_interpreters': candidates,
                  'package_source': str(self.wheelhouse) if self.wheelhouse else 'online index; network/wheel availability not yet established'}
        if state['valid']:
            report['python_groups'] = {}
            for group in PYTHON_GROUPS:
                try:report['python_groups'][group]=self.packages(group)
                except EnvironmentError as error:report['python_groups'][group]={'error':str(error)}
            if state['pip']:
                check = self.command(self.pip_command(['check']))
                report['pip_consistency'] = {'ok': check.returncode == 0, 'detail': check.stdout}
        baseline = report.get('python_groups', {}).get('baseline', {})
        report['python_baseline_ready'] = bool(state['valid'] and state['pip']
            and report.get('pip_consistency', {}).get('ok')
            and baseline.get('packages') and all(v['matches'] for v in baseline['packages'].values())
            and baseline.get('imports') and all(v['importable'] for v in baseline['imports'].values()))
        report['selected_optional_groups'] = self.groups(state, report.get('python_groups', {}).get('google', {}))[1:]
        report['python_selected_groups_ready'] = report['python_baseline_ready'] and all(
            self.group_ready(report.get('python_groups',{}).get(group,{})) for group in report['selected_optional_groups'])
        report['maintenance_lock'] = self.lock_status()
        if report['maintenance_lock'] in ('active','unavailable'):
            report['python_baseline_ready']=False
            report['python_selected_groups_ready']=False
        report['recommendation'] = self.recommendation(report)
        return report

    @staticmethod
    def group_ready(value):
        return bool(value.get('packages') and value.get('imports')
                    and all(v['matches'] for v in value['packages'].values())
                    and all(v['importable'] for v in value['imports'].values()))

    def lock_status(self):
        if self._lock_fd is not None:return 'owned_by_this_operation'
        try:
            fd=os.open(str(self.root/LOCK),os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        except FileNotFoundError:return 'idle'
        except OSError:return 'unavailable'
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:return 'unavailable'
            try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:return 'active'
            content = os.read(fd, 4096)
            return 'unavailable' if content and not content.startswith(b'LVS environment maintenance\n') else 'idle'
        except OSError:
            return 'unavailable'
        finally:os.close(fd)

    def recommendation(self, report):
        state=report['environment'];record=state.get('maintenance',{})
        if report.get('maintenance_lock') in ('active','unavailable'):
            return {'action':'wait','reason':'Maintenance is active or its lock cannot be inspected; resolve it before modifying the environment.'}
        if state.get('maintenance_error'):
            return {'action':'manual','reason':state['maintenance_error']}
        if record.get('status')=='cleanup_unconfirmed':
            return {'action':'manual','reason':'Installer cleanup was not confirmed. Retain backups, stop installer processes, then resolve the operation record manually.'}
        if record and record['root']!=str(self.root) and record['status']=='running':
            return {'action':'manual','reason':'Unresolved maintenance belongs to another path; do not automatically restore foreign backup paths.'}
        if record.get('operation')=='rebuild' and record.get('status')=='running':
            return {'action':'recover','reason':'An interrupted rebuild has retained recovery evidence. Review and restore the previous environment or retain the partial creation.'}
        config = self.venv / 'pyvenv.cfg'
        if self.venv.is_symlink() or (self.venv.exists() and (config.is_symlink() or not config.is_file())):
            return {'action':'manual','reason':'The .venv path is unrelated or unrecognized. Keep it in place and review technical details.'}
        if not isinstance(report['selected_interpreter'],str):
            return {'action':'select','reason':'Select a suitable installed base Python; the previous selection is unavailable or unsuitable.'}
        if not state['valid']:
            return {'action':'rebuild' if self.venv.exists() else 'create','reason':'; '.join(state['issues'])}
        chosen=report['selected_interpreter_details'];current=state['interpreter']
        if (Path(chosen['base_executable']).resolve()!=Path(current['base_executable']).resolve()
                or chosen['version'][:2]!=current['version'][:2] or interpreter_abi(chosen)!=interpreter_abi(current)):
            return {'action':'rebuild','reason':'Chosen Python differs from the existing environment; build fresh site-packages with the selected interpreter.'}
        if not state['pip']:
            if not state['interpreter'].get('ensurepip'):
                if chosen.get('venv') and chosen.get('ensurepip'):
                    return {'action':'rebuild','reason':'The current environment cannot restore pip in place.'}
                return {'action':'manual','reason':'Pip is missing and this Python cannot restore it. Ask your system or image administrator for matching venv and ensurepip support, or choose another Python in Advanced maintenance.'}
            return {'action':'repair','reason':'Repair pip with this environment’s ensurepip, then verify project pins/imports.'}
        if record.get('operation') in ('synchronize', 'tools') and record.get('status') in ('running', 'failed'):
            return {'action':'sync','reason':'A previous package update did not finish. Verify the required packages again.'}
        if not report['python_selected_groups_ready']:
            return {'action':'sync','reason':'Direct pins, imports or pip consistency need repair; synchronize the selected groups.'}
        return {'action':'reuse','reason':'Compatible environment and selected package groups verified. Reuse it; synchronize only when requested.'}

    @staticmethod
    def action_label(action):
        return {'reuse':'Keep using this environment', 'repair':'Repair Python environment',
                'create':'Set up Python environment', 'sync':'Update installed Python packages',
                'rebuild':'Rebuild Python environment', 'recover':'Recover interrupted setup',
                'select':'Choose an installed Python', 'wait':'Wait for maintenance to finish',
                'manual':'Resolve the reported problem first'}.get(action,action)

    def show_inspection(self, report):
        action = report['recommendation']['action']
        self.screens.write('Required Python packages: ' +
                           ('Verified' if report['python_baseline_ready'] else 'Need attention'))
        self.screens.write('Recommended action: ' + self.action_label(action))
        self.screens.write(self.operator_reason(report, action))
        missing = self.missing_python_support(report)
        if action in ('create', 'rebuild') and missing:
            self.screens.write('Selected Python is missing {} support. Ask your system or image '
                               'administrator for matching Python components.'.format(' and '.join(missing)))

    @staticmethod
    def missing_python_support(report):
        info = report['selected_interpreter_details']
        return [name for name in ('venv', 'ensurepip') if not info.get(name)]

    @staticmethod
    def operator_reason(report, action):
        reasons = {
            'reuse': 'Python and the selected packages passed their checks.',
            'create': 'This copy of LVS has no Python environment yet.',
            'repair': 'The package installer is missing. LVS can restore it locally.',
            'rebuild': 'The current environment needs fresh Python packages for this copy of LVS and its selected Python.',
            'recover': 'A previous setup stopped before it finished. LVS found recovery information.',
            'select': 'A suitable Python could not be selected. Check the Python prerequisites or choose an installed Python in Advanced maintenance.',
        }
        if action == 'sync':
            if report['recommendation']['action'] != 'sync':
                return 'LVS will check the installed packages against its required versions.'
            record = report['environment'].get('maintenance', {})
            if record.get('status') in ('running', 'failed'):
                return 'An earlier package operation did not finish. LVS will check the packages again.'
            return 'Some selected packages are missing, out of date, or failed their checks.'
        return reasons.get(action, report['recommendation']['reason'])

    @maintenance_operation
    def recover_interrupted(self, reviewed=False):
        record=self.operation_record()
        if record.get('status')!='running' or record.get('operation')!='rebuild':
            raise EnvironmentError('No automatically recoverable interrupted rebuild. Inspect retained paths manually.')
        if record['root']!=str(self.root):raise EnvironmentError('Refusing recovery from a foreign project path')
        backup=Path(record['backup']) if record.get('backup') else None
        old_identity = record.get('old_identity')
        current_identity = self.path_identity(self.venv)
        original_in_place = False
        if backup is not None:
            if backup.parent != self.root or not backup.name.startswith('.venv.backup-') or not old_identity:
                raise EnvironmentError('Backup identity cannot be verified; retain paths for manual recovery')
            original_in_place = (not backup.exists() and not backup.is_symlink()
                                 and current_identity == old_identity)
            if not original_in_place and self.path_identity(backup) != old_identity:
                raise EnvironmentError('Backup identity cannot be verified; retain paths for manual recovery')
        if (self.venv.exists() or self.venv.is_symlink()) and not original_in_place:
            if not record.get('new_identity') or current_identity != record['new_identity']:
                raise EnvironmentError('Replacement identity cannot be verified; no path will be moved')
        if not reviewed and not self.confirm(
                'Keep any unfinished environment and restore the verified backup, if needed. '
                'Stop LVS and external installers first.', 'Recover interrupted setup'):
            return False
        if original_in_place:
            self.save_operation(dict(record, status='restored'))
            self.output('Previous environment is already in place.')
            return True
        if self.venv.exists():
            failed=self.unique_backup('failed');self.venv.rename(failed);self.output('Partial creation retained: '+str(failed))
        if backup is not None:
            backup.rename(self.venv);self.output('Previous environment restored. Its current compatibility must still be checked.')
        self.save_operation(dict(record,status='restored' if backup is not None else 'failed'))
        return True

    def maintenance_plan(self, report, requested):
        action = report['recommendation']['action']
        if action in ('manual', 'wait', 'select'):
            raise EnvironmentError(self.operator_reason(report, action))
        if action != 'recover':
            if requested == 'rebuild':
                action = 'rebuild' if self.venv.exists() else 'create'
            elif action == 'reuse' and requested in ('sync', 'google'):
                action = 'sync'
        selected = report['selected_interpreter']
        if action in ('create', 'rebuild'):
            missing = self.missing_python_support(report)
            if missing:
                raise EnvironmentError('Selected Python is missing {} support. Ask your system or image '
                                       'administrator for matching Python components.'.format(' and '.join(missing)))
        groups = ['baseline'] + report['selected_optional_groups']
        if requested == 'google' and 'google' not in groups:
            groups.append('google')
        return action, groups, selected

    def guided_setup(self):
        """Review relevant system packages before the existing local Python setup."""
        if (sys.version_info < (3, 10) or not self.screens.stdin.isatty()
                or not self.screens.stdout.isatty()):
            return self.guided_maintenance()
        from Modules.lvs_system_dependencies import inspect_system_dependencies, readiness_lines
        from Modules.lvs_system_package_installation import (
            InstallationUnavailable, installation_frontend, install_reviewed, package_choices, review_installation,
            same_transaction, unavailable_reason,
        )
        from Modules.lvs_system_package_managers import QueryUnavailable

        report = self.diagnostics()
        if report['recommendation']['action'] == 'wait':
            return self.guided_maintenance()
        thermal, _ = self.thermal_readiness_details(report)
        try:
            inspection = inspect_system_dependencies(report, thermal)
            self._technical_output.append(json.dumps(inspection, indent=2))
        except (OSError, ValueError, QueryUnavailable) as error:
            self._technical_output.append(str(error))
            self.screens.write('System package inspection unavailable. Continuing with local Python setup.')
            return self.guided_maintenance()
        choices = package_choices(inspection)
        proposed = inspection['proposed_plan']
        if not choices or not installation_frontend(proposed['manager'], proposed['manager_path']):
            self.screens.write(unavailable_reason(inspection))
            for line in readiness_lines(inspection):
                self.screens.write(line)
            return self.guided_maintenance()
        scope = inspection['proposed_plan']['scope']
        self.screens.write('System packages for ' + ('this container root' if scope == 'container' else 'this Linux host'))
        defaults = [str(index) for index, choice in enumerate(choices, 1) if choice.default]
        for index, choice in enumerate(choices, 1):
            self.screens.write('{}. {} ({}) — {}'.format(index, choice.package,
                               'default' if choice.default else 'optional', ', '.join(choice.labels)))
        while True:
            raw = self.ask('Package numbers separated by commas [Enter defaults, 0 skip]: ').strip()
            if raw == '0':
                return self.guided_maintenance()
            numbers = list(dict.fromkeys(part.strip() for part in raw.split(','))) if raw else defaults
            if all(part.isascii() and part.isdecimal() and 1 <= int(part) <= len(choices) for part in numbers):
                break
            self.screens.write('Choose numbers from the listed packages, or 0 to skip.')
        selected = tuple(choices[int(part) - 1] for part in numbers)
        if not selected:
            return self.guided_maintenance()
        try:
            current_report = self.diagnostics()
            current_thermal, _ = self.thermal_readiness_details(current_report)
            review = review_installation(current_report, current_thermal, selected)
        except (InstallationUnavailable, QueryUnavailable, OSError, ValueError) as error:
            self._technical_output.append(str(error))
            return ['System package installation remains pending. ' + str(error).partition('\n')[0],
                    'No system package changes were made.']
        self.screens.write('Native solver preview (including automatic dependencies):')
        self.screens.write(review.transcript)
        if installation_frontend(review.manager, review.manager_path) in ('apk', 'dnf4'):
            self.screens.write('This package manager will install from the existing package cache with networking disabled.')
        self.screens.write('Native package manager protections remain active. Confirm its final transaction only if it matches this review. No repository refresh or package rollback is included.')
        environment_identity = self.path_identity(self.venv)
        interpreter = current_report['selected_interpreter_details']
        maintenance = current_report['environment'].get('maintenance')
        if not self.confirm('Install the reviewed system packages? System privilege may be requested. Stop LVS and external installers first.',
                            'Install reviewed system packages'):
            return False
        try:
            with self.maintenance_lock():
                current_report = self.diagnostics()
                if (self.path_identity(self.venv) != environment_identity
                        or current_report['selected_interpreter_details'] != interpreter
                        or current_report['environment'].get('maintenance') != maintenance):
                    return ['The LVS environment changed during review. Reopen setup to review the new plan.',
                            'No system package changes were made.']
                current_thermal, _ = self.thermal_readiness_details(current_report)
                current = review_installation(current_report, current_thermal, selected)
                if not same_transaction(review, current):
                    return ['System package transaction changed during review. Reopen setup to review the new plan.',
                            'No system package changes were made.']
                status = install_reviewed(review, current, approved=True)
        except KeyboardInterrupt:
            return ['System package operation interrupted; installer completion is unconfirmed.',
                    'Confirm the package manager has finished, then check system readiness before retrying.']
        except (InstallationUnavailable, QueryUnavailable, OSError, ValueError) as error:
            self._technical_output.append(str(error))
            return ['System package operation unavailable. ' + str(error).partition('\n')[0]]
        # Recheck the observed capabilities, even after a native failure or
        # cancellation. An exit code alone does not establish readiness.
        lines = ['System package manager exit status: {}'.format(status)]
        try:
            updated_report = self.diagnostics()
            updated_thermal, _ = self.thermal_readiness_details(updated_report)
            updated = inspect_system_dependencies(updated_report, updated_thermal)
            self._technical_output.append(json.dumps(updated, indent=2))
            observed = {row['id']: row for row in updated['capabilities']}
            unresolved = []
            for choice in selected:
                for capability in choice.capabilities:
                    row = observed.get(capability, {})
                    line = '{}: {}'.format(row.get('label', capability), row.get('status', 'unverified'))
                    if row.get('detail'):
                        line += ' — ' + row['detail']
                    lines.append(line)
                    if row.get('status') not in ('present', 'satisfied'):
                        unresolved.append(capability)
            if unresolved:
                lines.append('Some requested capabilities remain unresolved. Check system readiness for details.')
        except (OSError, ValueError, QueryUnavailable) as error:
            self._technical_output.append(str(error))
            return lines + ['Post-install readiness could not be established. Check system readiness before retrying.']
        if status:
            return lines + ['System package changes may be partial. Check readiness before retrying.']
        for line in lines:
            self.screens.write(line)
        result = self.guided_maintenance()
        return lines + (result if isinstance(result, list) else
                        ['Local Python maintenance cancelled.'] if result is False else ['Local Python maintenance completed.'])

    def guided_maintenance(self, requested=None):
        report = self.diagnostics()
        if self._ui_mode:
            self._technical_output.append(json.dumps(report, indent=2))
        action, groups, selected = self.maintenance_plan(report, requested)
        if action == 'reuse':
            return ['LVS Python packages are ready. No changes were needed.'] if self._ui_mode else False
        if self.wheelhouse and not self.wheelhouse.is_dir():
            raise EnvironmentError('The selected local package folder is unavailable: ' + str(self.wheelhouse))

        self.screens.write('Recommended action: ' + self.action_label(action))
        if requested != 'rebuild' or report['recommendation']['action'] == action:
            self.screens.write(self.operator_reason(report, action))
        changes = {
            'create': 'Create a local Python environment and install the required packages.',
            'repair': 'Restore pip and synchronize packages in the current environment. There is no package rollback.',
            'sync': 'Synchronize packages in the current environment. There is no package rollback.',
            'rebuild': 'Create a fresh local Python environment and keep the current one as a backup.',
            'recover': 'Restore the verified backup if needed and keep any unfinished files. Then check the '
                       'environment and finish setup, repairing packages in place or saving a backup before a rebuild if needed.',
        }
        self.screens.write(changes[action])
        if 'google' in groups:
            self.screens.write('This operation includes Google Drive packages.')
        self.screens.write('Package source: ' + (str(self.wheelhouse) if self.wheelhouse else 'Online package index'))
        identity = self.path_identity(self.venv)
        record = report['environment'].get('maintenance')
        if not self.confirm('Project files, results, settings and credentials are kept. Stop LVS and other installers first.',
                            'Start ' + ('Google Drive setup' if requested == 'google' else 'maintenance')):
            return False

        with self.maintenance_lock():
            current = self.diagnostics()
            if (self.maintenance_plan(current, requested) != (action, groups, selected)
                    or self.path_identity(self.venv) != identity or current['environment'].get('maintenance') != record
                    or current['selected_interpreter_details'] != report['selected_interpreter_details']):
                raise EnvironmentError('The environment changed during review. Start the operation again to review the new plan.')
            if action == 'recover':
                self.screens.write('Recovering the previous setup…')
                self.perform(lambda: self.recover_interrupted(reviewed=True))
                action, groups, selected = self.maintenance_plan(self.diagnostics(), requested)
            if action in ('create', 'rebuild'):
                self.screens.write('Creating the local Python environment…')
                self.perform(lambda: self.replace_environment(selected, groups))
            elif action != 'reuse':
                if action == 'repair':
                    self.screens.write('Restoring the local package installer…')
                self.perform(lambda: self.synchronize_groups(groups))
            if requested == 'google' and self._ui_mode:
                return self.google_status_screen(installed=True)
        return ['LVS Python packages and imports verified.'] if self._ui_mode else True

    def choose_python(self):
        options = self.candidates()
        for i, option in enumerate(options, 1):
            self.output('{}. {} {}'.format(i, option['path'], option['details'].get('version', option['details'].get('error'))))
        raw = self.ask('Python number or installed path (0 for automatic, Enter to keep current): ').strip()
        if raw == '0':
            self.selected = None
        elif raw:
            if raw.isdigit():
                if not 1 <= int(raw) <= len(options):
                    raise EnvironmentError('Interpreter option is out of range')
                raw = options[int(raw)-1]['path']
            old = self.selected
            self.selected = raw
            try:
                self.selected_python()
            except BaseException:
                self.selected = old
                raise
        self.output('Selected: ' + self.selected_python()[0])

    def choose_packages(self):
        raw = self.ask('Local wheel/package directory (Enter = online index): ').strip()
        if raw:
            path = Path(raw).expanduser().resolve()
            if not path.is_dir():
                raise EnvironmentError('Not a local package directory')
            self.wheelhouse = path
        else:
            self.wheelhouse = None

    def perform(self, function):
        """Collect backend chatter for optional details, without changing its work."""
        if not self._ui_mode:return function()
        previous=self.output
        self.output=lambda value:self._operation_log.append(str(value))
        try:return function()
        finally:self.output=previous

    @staticmethod
    def short_error(error):
        lines=[line.strip() for line in plain_text(error).splitlines() if line.strip()]
        useful=[line for line in lines if any(word in line.lower() for word in ('error','unavailable','denied','no space','unconfirmed','failed'))]
        message=(useful[-1] if useful else lines[-1]) if lines else 'The operation could not complete.'
        return message if len(message)<=300 else message[:297]+'...'

    def run_screen(self, title, function, summary=None):
        self.screens.open(title)
        self._ui_mode = True
        self._technical_output = []
        self._operation_log = []
        try:
            result = function()
            if isinstance(result, list):
                lines = result
            elif result is False:
                lines = ['Cancelled. No changes were made.']
            else:
                lines = [summary or 'Operation completed.']
        except KeyboardInterrupt as error:
            lines=['Operation interrupted. Check system readiness before trying again.']
            self._technical_output.append('KeyboardInterrupt: '+str(error))
        except EOFError:
            lines=['Input closed. No further operation will be started.']
        except (EnvironmentError,OSError,ValueError,KeyError) as error:
            lines=['Operation did not complete.',self.short_error(str(error))]
            self._technical_output.append(str(error))
        finally:
            self._ui_mode = False
        restored = any(message.startswith('Previous environment restored') for message in self._operation_log)
        for message in self._operation_log:
            if restored and message.startswith('Previous environment retained:') and not Path(message.split(': ', 1)[1]).exists():
                continue
            if message.startswith(('Previous environment', 'Partial replacement retained:', 'Partial creation retained:',
                                   'Previous helper retained:', 'Recovery failed.')):
                message=message.replace('Previous environment retained:', 'Previous environment saved as backup:')
                message=message.replace('Partial replacement retained:', 'Unfinished environment saved for recovery:').replace('Partial creation retained:', 'Unfinished environment saved for recovery:')
                if message not in lines:lines.append(message)
        try:
            record=self.operation_record()
            if record.get('status') in ('failed','running','cleanup_unconfirmed'):
                if record['status'] == 'cleanup_unconfirmed':
                    lines.append('Installer cleanup is not confirmed. Keep all environments and backups, and stop installer processes before manual recovery.')
                elif record['operation'] in ('synchronize', 'tools'):
                    lines.append('The package update may be partial. It has not been rolled back. Check system readiness before retrying.')
                else:
                    lines.append('Setup recovery may still be needed. Keep saved environments and check system readiness.')
        except (EnvironmentError,OSError,ValueError) as error:
            lines.append('Recovery information could not be read. Keep all saved environments and review technical details.')
            self._technical_output.append(str(error))
        details='\n\n'.join(self._technical_output+self._operation_log)
        return self.screens.results(title + ' — results', lines, details)

    def choose_submenu(self, title, options, default):
        self.screens.open(title)
        for number, label in enumerate(options, 1):
            self.screens.write('{}. {}'.format(number, label))
        return self.ask('Choose [{}]: '.format(default)).strip() or str(default)

    def thermal_readiness_details(self, report):
        selected = report['selected_interpreter']
        lines = []
        value = {}
        if not isinstance(selected, str):
            lines.append('Thermal Assist prerequisites: Not checked. A compatible Python is required.')
        else:
            try:
                checked = self.checked([selected, '-I', '-S', '-c', THERMAL_CHECK, str(self.root)])
                value = json.loads(checked.stdout)
                lines.append('Thermal Assist prerequisites: ' +
                             ('Detected' if value['status'] == 'PREREQUISITES_DETECTED' else 'Unavailable'))
                lines.extend(value[key] for key in ('reason', 'action') if value.get(key))
                smartctl = value.get('dependencies', {}).get('smartctl', {})
                if smartctl.get('detail'):
                    lines.append('Optional SMART support: ' + smartctl['detail'])
            except (EnvironmentError, ValueError, KeyError) as error:
                self._technical_output.append(str(error))
                lines.append('Thermal Assist prerequisites: Check could not complete. See technical details.')
        return value, lines

    def system_readiness(self):
        report = self.diagnostics()
        self._technical_output.append(json.dumps(report, indent=2))
        self.show_inspection(report)
        for path in report['environment']['retained_environments'][:3]:
            self.screens.write('Saved environment: ' + path)
        value, lines = self.thermal_readiness_details(report)
        if sys.version_info >= (3, 10):
            from Modules.lvs_system_dependencies import inspect_system_dependencies, readiness_lines
            try:
                dependencies = inspect_system_dependencies(report, value)
                self._technical_output.append(json.dumps(dependencies, indent=2))
                lines.extend(readiness_lines(dependencies))
            except (OSError, RuntimeError, ValueError) as error:
                self._technical_output.append(str(error))
                lines.append('System dependency inspection could not complete. See technical details.')
        else:
            lines.append('Open setup.sh with a compatible Python to check system package providers.')
        lines.append('Inspection finished. No helpers were built, packages changed, or workloads started.')
        return lines

    def google_status_screen(self, installed=False):
        value = self.google_readiness()
        self._technical_output.append(json.dumps(value, indent=2))
        lines = ['LVS Python packages and imports verified.'] if installed else []
        lines.append('Google Python packages: ' +
                     ('Required versions installed' if value['python_dependencies_installed'] else 'Need installation or update'))
        lines.append('Google Python imports: ' + ('Working' if value['python_modules_importable'] else 'Unavailable'))
        readiness = value['existing_uploader_readiness']
        for key, label, available, missing in (
                ('credential_exists', 'Credentials file', 'Found', 'Missing'),
                ('shared_drive_id_configured', 'Shared Drive configuration', 'Configured', 'Missing'),
                ('dns_ok', 'Google DNS lookup', 'Resolved', 'Lookup failed')):
            state = readiness.get(key)
            lines.append(label + ': ' + (available if state is True else missing if state is False else 'Not checked'))
        lines.append('Uploader readiness: ' + ('Ready for an upload attempt' if value['overall_uploader_readiness'] else 'Not ready'))
        lines.append('Authentication and upload permissions were not tested.')
        return lines

    def advanced_menu(self):
        while True:
            choice = self.choose_submenu('Advanced maintenance', (
                'Choose an installed Python', 'Choose online or local packages',
                'Update pip and packaging tools', 'Force a fresh Python environment',
                'Build and check native helpers', 'Run full dependency check and save a report',
                'Back to the main menu'), 7)
            if choice == '7':
                return 'back'
            if choice == '1':
                reply = self.run_screen('Choose Python', self.choose_python,
                                        summary='Python selection applies to this session. No environment was replaced.')
            elif choice == '2':
                reply = self.run_screen('Choose package source', self.choose_packages,
                                        summary='Package source applies to this session. No packages were changed.')
            elif choice == '3':
                reply = self.run_screen('Update pip and packaging tools', lambda: self.perform(self.upgrade_tools),
                                        summary='Packaging tools updated and selected packages verified.')
            elif choice == '4':
                reply = self.run_screen('Force a fresh Python environment', lambda: self.guided_maintenance('rebuild'))
            elif choice == '5':
                reply = self.run_screen('Native helper programs', lambda: self.perform(lambda: self.bridge(
                    NATIVE, 'Build native helpers, keep existing binaries as backups and run readiness queries. '
                    'No stress workload will run.')), summary='Native helper build and readiness queries completed.')
            elif choice == '6':
                reply = self.run_screen('Full LVS dependency check', lambda: self.perform(lambda: self.bridge(
                    DEPENDENCIES, 'Check system and hardware dependencies and save a report. '
                    'This can build native helpers and check DNS.')), summary='Dependency checks completed. '
                    'See technical details for findings and the saved report.')
            else:
                reply = self.screens.results('Invalid choice', ['Choose a number from 1 to 7.'])
            if reply == 'exit':
                return reply

    def google_menu(self):
        choice = self.choose_submenu('Google Drive support', (
            'Install or update Google Drive packages', 'Check Google Drive readiness', 'Back to the main menu'), 3)
        if choice == '1':
            return self.run_screen('Google Drive setup', lambda: self.guided_maintenance('google'))
        if choice == '2':
            return self.run_screen('Google Drive readiness', self.google_status_screen)
        if choice != '3':
            return self.screens.results('Invalid choice', ['Choose a number from 1 to 3.'])
        return 'back'

    def menu(self):
        try:
            while True:
                choice = self.choose_submenu('LVS Environment Manager', (
                    'Set up or repair LVS', 'Update LVS dependencies', 'Google Drive support',
                    'Check system readiness', 'Advanced maintenance', 'Exit'), 1)
                if choice == '6':
                    return
                if choice == '1':
                    reply = self.run_screen('Set up or repair LVS', self.guided_setup)
                elif choice == '2':
                    reply = self.run_screen('Update LVS dependencies', lambda: self.guided_maintenance('sync'))
                elif choice == '3':
                    reply = self.google_menu()
                elif choice == '4':
                    reply = self.run_screen('System readiness', self.system_readiness)
                elif choice == '5':
                    reply = self.advanced_menu()
                else:
                    reply = self.screens.results('Invalid choice', ['Choose a number from 1 to 6.'])
                if reply == 'exit':
                    return
        except (EOFError, KeyboardInterrupt):
            self.screens.write('\nClosing the manager. No further operation will be started.')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='print local bootstrap diagnostics without installing/building')
    parser.add_argument('--python', dest='selected', help='explicit installed base Python interpreter')
    parser.add_argument('--wheelhouse', help='offline local packages; pip uses --no-index --find-links')
    parser.add_argument('--thermal-check', action='store_true', help='check on-demand Thermal Assist platform requirements')
    parser.add_argument('--thermal-prepare', action='store_true', help='historical administrator workflow: prepare an offline legacy bundle')
    parser.add_argument('--fio', help='approved fio 3.42 executable for one-time import')
    parser.add_argument('--approved-fio-sha256')
    parser.add_argument('--approved-source')
    args = parser.parse_args(argv)
    if sum(bool(v) for v in (args.check,args.thermal_check,args.thermal_prepare))>1:parser.error('Select one inspection/preparation operation')
    manager = EnvironmentManager(selected=args.selected, wheelhouse=args.wheelhouse)
    if args.thermal_check or args.thermal_prepare:
        manager.thermal_operation(args.thermal_prepare,args.fio,args.approved_fio_sha256,args.approved_source);return 0
    if args.check:
        try:
            print(json.dumps(manager.diagnostics(), indent=2));return 0
        except (EnvironmentError, OSError, ValueError, KeyError) as error:
            print('Environment diagnostics incomplete: ' + str(error));return 1
    manager.menu()
    return 0


if __name__ == '__main__':
    sys.exit(main())

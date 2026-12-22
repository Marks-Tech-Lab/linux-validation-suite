"""Passive capability inventory and proposed system dependency plan for setup."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sysconfig
from shutil import which
import tempfile
from xml.etree import ElementTree

from .lvs_backend_readiness import BACKEND_COMMAND_NAMES
from .lvs_fio_backend import storage_benchmark_capability
from .lvs_gpu_identity import gpu_vendor_family_from_inventory
from .lvs_native_helpers import find_c_compiler
from .lvs_storage_health import STORAGE_HEALTH_TOOL_ARGS
from .lvs_system_package_managers import (
    QuerySession, QueryUnavailable, discover_managers, management_context, read_file, system_tool,
)
from .lvs_telemetry_gpu import discover_gpu_cards
from .lvs_vulkan_runtime import parse_vulkaninfo_summary

# Hints are exact names for the specified package family. Native file/virtual
# lookups supplement hints. A hint is never reported as a provider on its own.
COMMAND_PACKAGES = {
    'stress-ng': {'apt-get': ('stress-ng',), 'apk': ('stress-ng',), 'pacman': ('stress-ng',)},
    'glmark2': {'apt-get': ('glmark2',), 'apk': ('glmark2',)},
    'vkmark': {'apt-get': ('vkmark',), 'pacman': ('vkmark',)},
    'vkcube': {'apt-get': ('vulkan-tools',), 'pacman': ('vulkan-tools',)},
    'glxgears': {'apt-get': ('mesa-utils',), 'pacman': ('mesa-utils',)},
    'vulkaninfo': {'apt-get': ('vulkan-tools',), 'apk': ('vulkan-tools',), 'pacman': ('vulkan-tools',)},
    'clinfo': {'apt-get': ('clinfo',), 'apk': ('clinfo',), 'pacman': ('clinfo',)},
    'lsblk': {'apt-get': ('util-linux',), 'pacman': ('util-linux',)},
    'udevadm': {'apt-get': ('udev',), 'pacman': ('systemd',)},
    'smartctl': {'apt-get': ('smartmontools',), 'apk': ('smartmontools',), 'pacman': ('smartmontools',)},
    'nvme': {'apt-get': ('nvme-cli',), 'apk': ('nvme-cli',), 'pacman': ('nvme-cli',)},
    'fio': {'apt-get': ('fio',), 'apk': ('fio',), 'pacman': ('fio',)},
    'ipmitool': {'apt-get': ('ipmitool',), 'apk': ('ipmitool',), 'pacman': ('ipmitool',)},
    'ipmi-sensors': {'apt-get': ('freeipmi-tools',), 'apk': ('freeipmi',), 'pacman': ('freeipmi',)},
    'intel_gpu_top': {'apt-get': ('intel-gpu-tools',), 'pacman': ('intel-gpu-tools',)},
    'make': {'apt-get': ('make',), 'apk': ('make',), 'pacman': ('make',)},
    'ld': {'apt-get': ('binutils',), 'pacman': ('binutils',)},
}
LIBRARIES = {
    'OpenCL loader': ('libOpenCL.so.1', {'apt-get': ('ocl-icd-libopencl1',),
                                        'pacman': ('ocl-icd',)}),
    'Vulkan loader': ('libvulkan.so.1', {'apt-get': ('libvulkan1',),
                                       'pacman': ('vulkan-icd-loader',)}),
    'EGL loader': ('libEGL.so.1', {'apt-get': ('libegl1',), 'pacman': ('libglvnd',)}),
    'OpenGL ES loader': ('libGLESv2.so.2', {'apt-get': ('libgles2',), 'pacman': ('libglvnd',)}),
}
PRIORITY = {'required': 0, 'recommended': 1, 'hardware-dependent': 2, 'optional': 3}
CHECK_FAILURES = (OSError, QueryUnavailable, subprocess.SubprocessError)


def capability(key, label, priority, status, detail='', *, files=(), packages=None, apk_virtual=None):
    return dict(id=key, label=label, priority=priority, status=status, detail=detail,
                files=files, packages=packages or {}, apk_virtual=apk_virtual)


def probe_failure(value):
    if 'permission denied' in value.lower() or 'operation not permitted' in value.lower():
        return 'insufficient_privileges'
    return 'unusable'


def command_capability(name, priority, query, tool, *, applicable=True, args=None):
    row = capability(name, name, priority, 'not_applicable',
                     'Relevant hardware was not observed in this environment.',
                     files=('/usr/bin/' + name, '/usr/sbin/' + name),
                     packages=COMMAND_PACKAGES.get(name), apk_virtual='cmd:' + name)
    if not applicable:
        return row
    path = tool(name)
    if not path:
        # A private/local installation may be usable by a workload. Inspecting
        # packages must not run a PATH wrapper or infer a host package is needed.
        observed = which(name)
        return dict(row, status='unverified' if observed else 'missing', path=observed,
                    detail='Only a non-system executable was found.' if observed else 'System executable not found.')
    if args is None:
        return dict(row, status='present', path=path, detail='Executable found. Device access was not tested.')
    try:
        checked = query.run([path, *args])
    except CHECK_FAILURES as error:
        return dict(row, status='unverified', path=path, detail=str(error))
    output = (checked.stderr if checked.returncode else checked.stdout) or checked.stdout or checked.stderr
    return dict(row, status=probe_failure(output) if checked.returncode else 'satisfied', path=path,
                detail=(output.splitlines() or ['Tool query completed.'])[0][:300])


def python_capabilities(report):
    policy, selected = report['python_policy'], report.get('selected_interpreter_details', {})
    baseline = report['environment']['valid'] and report['environment']['pip']
    minimum = '.'.join(map(str, policy['minimum']))
    if not selected:
        yield capability('python', 'Python ' + minimum + ' or newer', 'required',
                         'missing' if not report['available_interpreters'] else 'unverified',
                         'A usable base interpreter could not be selected.',
                         files=('/usr/bin/python3',), packages={'apt-get': ('python3',), 'apk': ('python3',),
                                                             'pacman': ('python',)}, apk_virtual='cmd:python3')
        return
    version = '.'.join(map(str, selected['version'][:2]))
    distro_python = selected.get('base_executable', '').startswith(('/usr/bin/', '/bin/'))
    yield capability('python', 'Compatible base Python', 'required', 'satisfied', version)
    for module in ('venv', 'ensurepip'):
        path = f'/usr/lib/python{version}/{module}/__init__.py'
        status = 'satisfied' if selected.get(module) else 'missing' if distro_python else 'unverified'
        yield capability('python_' + module, f'Python {version} {module}',
                         'recommended' if baseline else 'required', status,
                         'Matching support for the selected interpreter.' if distro_python else
                         'This interpreter may require components from its own provider.',
                         files=(path, path.replace('/lib/', '/lib64/')) if distro_python else (),
                         packages={'apt-get': (f'python{version}-venv',)} if distro_python else {})


def compiler_capabilities(query, tool):
    compiler = find_c_compiler(tool)
    row = capability('compiler', 'Native C compiler and standard headers', 'recommended', 'missing',
                     'No system gcc or cc was found.', files=('/usr/bin/gcc', '/usr/bin/cc'),
                     packages={'apt-get': ('gcc',), 'pacman': ('gcc',), 'apk': ('gcc',)},
                     apk_virtual='cmd:gcc')
    if not compiler and (private_compiler := find_c_compiler(which)):
        yield dict(row, status='unverified', path=private_compiler, detail='Only a non-system compiler was found.')
    elif compiler:
        try:
            result = query.run([compiler, '-E', '-x', 'c', '-include', 'stdlib.h', '-include',
                                'pthread.h', '-o', '/dev/null', '/dev/null'])
            if not result.returncode:
                yield dict(row, status='satisfied', path=compiler, detail='Standard C headers passed preprocessing.')
            else:
                yield dict(row, status=probe_failure(result.stderr), path=compiler, detail=result.stderr[:300])
                if re_search_missing_header(result.stderr):
                    yield capability('c_headers', 'Native C development headers', 'recommended', 'missing',
                                     'The compiler could not locate required standard headers.',
                                     files=('/usr/include/stdlib.h', '/usr/include/pthread.h'),
                                     packages={'apt-get': ('libc6-dev',), 'apk': ('musl-dev',),
                                               'pacman': ('glibc',)})
        except CHECK_FAILURES as error:
            yield dict(row, status='unverified', path=compiler, detail=str(error))
    else:
        yield row


def re_search_missing_header(output):
    return any(f'{header}: No such file or directory' in output for header in ('stdlib.h', 'pthread.h'))


def gpu_capabilities(query, tool, interpreter, cards, *, dev_drm=Path('/dev/dri')):
    render_names = {str(card.get('render_node', '')).split('/')[-1] for card in cards} - {''}
    render = [dev_drm / name for name in render_names]
    access = {path.name: ('satisfied' if os.access(path, os.R_OK | os.W_OK) else 'insufficient_privileges')
              if path.exists() else 'unavailable' for path in render}
    accessible = 'satisfied' in access.values()
    exposed = any(state != 'unavailable' for state in access.values())
    if cards:
        status = ('satisfied' if accessible else 'insufficient_privileges' if exposed else 'unavailable')
        detail = {'satisfied': 'At least one DRM render node is accessible.',
                  'insufficient_privileges': 'Detected DRM render nodes are inaccessible to this user.',
                  'unavailable': 'GPU inventory found, but no render node is exposed in this environment.'}[status]
    else:
        status, detail = 'unverified', 'No GPU inventory was observed in this environment.'
    yield dict(capability('gpu_access', 'GPU device access', 'hardware-dependent', status, detail),
               render_nodes=access)
    if not cards:
        return
    for label, (soname, packages) in LIBRARIES.items():
        multiarch = sysconfig.get_config_var('MULTIARCH')
        locations = ['/usr/lib/' + soname, '/usr/lib64/' + soname]
        if multiarch:
            locations.append(f'/usr/lib/{multiarch}/{soname}')
        row = capability(soname, label, 'hardware-dependent', 'unverified',
                         'A compatible Python is required for the loader check.', files=tuple(locations),
                         packages=packages, apk_virtual='so:' + soname)
        if not isinstance(interpreter, str):
            yield row
            continue
        try:
            check = query.run([interpreter, '-I', '-S', '-B', '-c',
                               'import ctypes,sys;ctypes.CDLL(sys.argv[1])', soname])
            if not check.returncode:
                yield dict(row, status='satisfied', detail='Loader opens. Device support is a separate check.')
            else:
                detail = (check.stderr.splitlines() or ['Loader check failed.'])[-1]
                missing = f'{soname}: cannot open shared object file: No such file' in detail
                yield dict(row, status='missing' if missing else probe_failure(detail), detail=detail)
        except CHECK_FAILURES as error:
            yield dict(row, status='unverified', detail=str(error))
    vulkaninfo = tool('vulkaninfo')
    if vulkaninfo and accessible:
        try:
            check = query.run([vulkaninfo, '--summary'])
            detail = parse_vulkaninfo_summary(check.stdout, check.stderr, check.returncode)
            physical = any(str(device.get('deviceType', '')).endswith('_GPU') for device in detail['devices'])
            status = probe_failure(check.stderr) if check.returncode else 'satisfied' if physical else 'unsupported'
            yield capability('vulkan_devices', 'Vulkan hardware enumeration', 'hardware-dependent', status,
                             'Vulkan reported a hardware GPU.' if status == 'satisfied' else
                             'No hardware Vulkan device was verified. ' + detail['reason'][:220])
        except CHECK_FAILURES as error:
            yield capability('vulkan_devices', 'Vulkan hardware enumeration', 'hardware-dependent', 'unverified', str(error))


def capability_inventory(report, thermal, query, tool=system_tool, cards=None, *, sys_root=Path('/sys')):
    cards = discover_gpu_cards(sys_root / 'class/drm', sys_root / 'bus/platform/devices') if cards is None else cards
    vendors = {gpu_vendor_family_from_inventory(card) for card in cards}
    nvme = any((sys_root / 'class/nvme').glob('nvme[0-9]*'))
    bmc = Path('/dev/ipmi0').exists() or (sys_root / 'class/ipmi/ipmi0').exists()
    rows = list(python_capabilities(report))
    rows.extend(compiler_capabilities(query, tool))
    bundled_toolchain = thermal.get('build_path') == 'bundled_fio'
    rows.extend(command_capability(name, 'recommended' if bundled_toolchain else 'optional',
                                   query, tool, args=('--version',)) for name in ('make', 'ld'))
    for name in (*BACKEND_COMMAND_NAMES, 'vulkaninfo', 'clinfo'):
        applicable = (('nvidia' in vendors) if name == 'nvidia-smi' else ('intel' in vendors)
                      if name == 'intel_gpu_top' else bmc if name in ('ipmitool', 'ipmi-sensors')
                      else bool(cards) if name != 'stress-ng' else True)
        # Avoid benchmarks and interactive telemetry commands. Version-only
        # checks are used when explicitly supported by the utility.
        args = {'stress-ng': ('--version',), 'ipmitool': ('-V',), 'ipmi-sensors': ('--version',)}.get(name)
        rows.append(command_capability(name, 'optional' if name == 'stress-ng' else 'hardware-dependent',
                                       query, tool, applicable=applicable, args=args))
    for name, args in STORAGE_HEALTH_TOOL_ARGS.items():
        rows.append(command_capability(name, 'hardware-dependent' if name == 'nvme' else 'recommended'
                                       if name == 'lsblk' else 'optional', query, tool,
                                       applicable=name != 'nvme' or nvme, args=args))
    fio = command_capability('fio', 'optional', query, tool)
    if fio['status'] == 'present':
        try:
            evidence = storage_benchmark_capability(which=tool, run=query.run)
            fio = dict(fio, status='satisfied' if evidence['benchmark_mode_available'] else 'unusable',
                       detail='The libaio engine is available.' if evidence['benchmark_mode_available']
                       else ' '.join(evidence['notes']), benchmark=evidence)
        except CHECK_FAILURES as error:
            fio = dict(fio, status='unverified', detail=str(error))
    rows.append(fio)
    if thermal:
        rows.append(capability('thermal_platform', 'Thermal Assist platform prerequisites', 'hardware-dependent',
                               'present' if thermal['status'] == 'PREREQUISITES_DETECTED' else 'unavailable',
                               thermal.get('reason', '')))
    rows.extend(gpu_capabilities(query, tool, report['selected_interpreter'], cards))
    return sorted(rows, key=lambda row: PRIORITY[row['priority']])


def resolve_plan(capabilities, manager, authority, context):
    def has_query(row):
        return bool(row['files'] or row['packages'].get(manager.family) or row.get('apk_virtual'))

    gaps = [row for row in capabilities if row['status'] in ('missing', 'unusable')]
    errors = (QueryUnavailable, OSError, ValueError, ElementTree.ParseError)
    metadata, metadata_detail = 'not_checked', ''
    if manager and any(has_query(row) for row in gaps):
        try:
            metadata = manager.metadata()
        except errors as error:
            metadata, metadata_detail = 'unavailable', str(error)
    items = []
    for row in gaps:
        entry = {'capability': row['id'], 'priority': row['priority'], 'observed': row['status'],
                 'status': 'authority_unverified' if not manager else 'unresolved',
                 'providers': [], 'installed_providers': []}
        if manager and has_query(row):
            try:
                installed = manager.installed_providers(row)
                entry['installed_providers'] = installed
                if metadata != 'cached':
                    entry['metadata_issue'] = ('repository_metadata_expired' if metadata == 'expired'
                                               else 'repository_metadata_unavailable')
                    entry['status'] = 'installed_provider_unusable' if installed else entry['metadata_issue']
                else:
                    available, repository_installed, searched = manager.providers(row)
                    installed = sorted(set(installed) | set(repository_installed))
                    entry.update(providers=available, installed_providers=installed)
                    if installed:
                        entry['status'] = 'installed_provider_unusable'
                    elif len(available) > 1:
                        entry['status'] = 'multiple_providers'
                    elif available:
                        entry['status'] = 'provider_available'
                    elif searched:
                        entry['status'] = 'no_provider_in_cached_metadata'
            except errors as error:
                entry.update(status='installed_provider_unusable' if entry['installed_providers']
                             else 'query_incomplete', detail=str(error))
        items.append(entry)
    return {'schema_version': 1, 'action': 'review_only', 'authority': authority,
            'scope': context['kind'], 'target': context['target'],
            'manager': manager.name if manager else None, 'manager_path': manager.path if manager else None,
            'metadata': metadata, 'metadata_detail': metadata_detail, 'items': items}


def inspect_system_dependency_context(report, thermal, query, tool=system_tool):
    context = management_context(query, tool=tool)
    context, managers, selected, authority = discover_managers(query, context, tool=tool)
    rows = capability_inventory(report, thermal or {}, query, tool)
    inspection = {'kind': 'system_dependency_inspection', 'schema_version': 1, 'context': context,
                  'managers': managers, 'capabilities': rows,
                  'proposed_plan': resolve_plan(rows, selected, authority, context)}
    return inspection, selected


def inspect_system_dependencies(report, thermal=None, *, tool=system_tool):
    with tempfile.TemporaryDirectory(prefix='lvs-system-readiness-') as scratch:
        query = QuerySession(Path(scratch))
        inspection, _ = inspect_system_dependency_context(report, thermal, query, tool)
        return inspection


def readiness_lines(report):
    context = {'mutable_native': 'Mutable Linux host', 'container': 'Container (current root only)',
               'image_based': 'Image-managed host', 'ambiguous': 'Management context could not be verified'}
    plan = report['proposed_plan']
    yield 'System package context: ' + context[report['context']['kind']]
    if plan['manager']:
        yield 'System package provider: ' + plan['manager']
    elif plan['authority'] == 'image_managed':
        images = ', '.join(report['context']['image_managers'])
        yield 'System package provider: Image provisioning' + (f' ({images})' if images else '')
    elif plan['authority'] == 'ambiguous_managers':
        yield 'System package provider: Multiple managers have evidence for this root. Selection needs review.'
    else:
        yield 'System package provider: No functional manager with verified authority.'
    rows = report['capabilities']
    by_id = {row['id']: row for row in rows}
    gaps = [item for item in plan['items'] if item['priority'] in ('required', 'recommended')]
    for item in gaps[:4]:
        row = by_id[item['capability']]
        outcome = {'multiple_providers': 'Multiple packages found',
                   'installed_provider_unusable': 'Installed provider needs attention',
                   'repository_metadata_unavailable': 'Local repository metadata unavailable',
                   'repository_metadata_expired': 'Local repository metadata expired',
                   'no_provider_in_cached_metadata': 'No provider in cached metadata',
                   'query_incomplete': 'Provider query incomplete'}.get(item['status'], 'Provider unresolved')
        if item['status'] == 'provider_available':
            outcome = 'Cached provider: ' + item['providers'][0]
        problem = 'missing' if row['status'] == 'missing' else 'installed software could not run or lacks support'
        yield f"{row['label']} ({row['priority']}) — {problem}. {outcome}."
    optional = len(plan['items']) - len(gaps)
    if optional or len(gaps) > 4:
        yield 'Additional dependency findings are available in Technical details.'
    issues = [row for row in rows if row['status'] in ('insufficient_privileges', 'unsupported')]
    for row in issues[:2]:
        yield row['label'] + ' — ' + row['detail']

"""Thermal inventory, authoritative stack ancestry and guarded descriptor handoff."""
from __future__ import annotations

from collections import defaultdict
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct

from .lvs_storage_thermal_crypt import crypt_status, lvm_dependencies, lvm_status
from .lvs_storage_thermal_mounts import overlay_layers, composefs_image
from .lvs_storage_thermal_stacks import block_signature, inactive_member_identity, md_status, zfs_pools
from .lvs_storage_thermal_system import TRANSIENT_MODE

from .lvs_storage_inventory import build_storage_device_entry, clean_storage_value
from .lvs_storage_benchmark_target import parse_mountinfo, StorageTargetResolver
from .lvs_telemetry_storage_sources import (
    looks_like_storage_hwmon,
    read_storage_temperature_path,
    valid_storage_firmware_limit,
    sensor_label,
)

MOUNT_NAMESPACE_UNVERIFIED = 'mount namespace proof unavailable; authorized native-host discovery required'
ZFS_PRIVILEGE_PENDING = 'imported ZFS membership requires authorized native-host discovery'
SWAP_PRIVILEGE_PENDING = 'swap ancestry requires authorized native-host discovery'
INACTIVE_SIGNATURES = {'LVM2_member', 'zfs_member'}


def inactive_members(ownership):
    return [owner for owner in ownership or () if owner.get('ownership_state') == 'verified_inactive']


def physical_identity_conflicts(records):
    """Report overlapping identity claims without treating any path as authoritative."""
    claims = defaultdict(list)
    for index, row in enumerate(records):
        identity = row['identity']
        claims['physical ID', row['device_id']].append(index)
        if identity.get('sysfs'):
            claims['canonical sysfs path', identity['sysfs']].append(index)
        major, minor = identity.get('major', -1), identity.get('minor', -1)
        if major >= 0 and minor >= 0:
            claims['kernel device number', f'{major}:{minor}'].append(index)
        if identity.get('serial'):
            claims['transport/serial', f"{row['transport']}:{identity['serial']}"].append(index)
    conflicts = defaultdict(list)
    for (kind, value), indices in claims.items():
        if len(indices) < 2:
            continue
        endpoints = ', '.join(records[i]['identity']['path'] for i in indices)
        reason = f'Ambiguous physical identity: {kind} {value} shared by {endpoints}'
        for index in indices:
            conflicts[index].append(reason)
    return conflicts


def text(path: Path, default: str = '') -> str:
    try:
        return path.read_text().strip()
    except (OSError, UnicodeError):
        return default


class ThermalTargets:
    def __init__(self, sys_class=Path('/sys/class/block'), dev_root=Path('/dev'),
                 proc=Path('/proc'), udev=Path('/run/udev/data'), hwmon=Path('/sys/class/hwmon'),
                 sys_fs_btrfs=Path('/sys/fs/btrfs'), sys_module=Path('/sys/module'),
                 sys_dev_block=Path('/sys/dev/block')):
        self.sys_class, self.dev_root, self.proc, self.udev, self.hwmon = map(Path, (sys_class,dev_root,proc,udev,hwmon))
        self.sys_fs_btrfs=Path(sys_fs_btrfs)
        self.sys_module=Path(sys_module)
        self.sys_dev_block=Path(sys_dev_block)
        self.zfs_ownership = {}
        self.stack_status_cache = {}

    def leaves(self, name: str, seen=()) -> set[str]:
        if len(seen)>=32 or name in seen or not (self.sys_class/name).exists():
            raise ValueError('missing/cyclic block topology')
        node = self.sys_class/name
        if (node/'partition').exists():
            return self.leaves(node.resolve().parent.name, (*seen,name))
        children = list((node/'slaves').iterdir())
        if children:
            return set().union(*(self.leaves(c.name, (*seen,name)) for c in children))
        if name.startswith(('dm-', 'md', 'zd')):
            raise ValueError('logical block endpoint has no proven physical membership')
        return {name}

    def udev_properties(self, device):
        return dict(line[2:].split('=',1) for line in text(self.udev/f'b{device}').splitlines()
                    if line.startswith('E:') and '=' in line)

    def member_label(self, endpoint):
        return {k.removeprefix('ID_FS_'): v for k, v in
                self.udev_properties(text(endpoint/'dev')).items() if k.startswith('ID_FS_')}

    def mount_swap_generation(self, mounts, swaps):
        swap_identity = '\n'.join(' '.join((f[0], f[1], f[2], f[-1]))
                                  for line in swaps.splitlines()[1:] if len(f := line.split()) >= 5)
        return hashlib.sha256((mounts+'\n'+swap_identity).encode()).hexdigest()

    def zfs_kernel_names(self, *, prove_empty=False):
        kstat = self.proc/'spl/kstat/zfs'
        try:
            entries = list(kstat.iterdir())
        except FileNotFoundError:
            if prove_empty:
                # An unavailable kstat tree is not an empty imported-pool
                # inventory if the kernel has loaded ZFS.
                modules = (self.proc/'modules').read_text().splitlines()
                if (not self.sys_module.is_dir() or (self.sys_module/'zfs').exists()
                        or any(line.split()[0] == 'zfs' for line in modules if line.split())):
                    raise ValueError('imported ZFS pool inventory unavailable')
            return set()
        return {entry.name for entry in entries if stat.S_ISDIR(entry.stat().st_mode)}

    def imported_zfs(self, bydev):
        names=self.zfs_kernel_names()
        if not names:
            return {}
        if os.geteuid() != 0:
            raise PermissionError('imported ZFS inventory requires privileged discovery')
        def identity(path):
            info=path.stat()
            key=f'{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}'
            if not stat.S_ISBLK(info.st_mode) or key not in bydev:
                raise ValueError('ZFS block member identity unavailable')
            endpoint=bydev[key]
            if text(self.sys_class/endpoint/'dev')!=key:
                raise ValueError('ZFS block member identity changed')
            return endpoint,key,self.leaves(endpoint)
        def labels(device):
            return {k.removeprefix('ID_FS_'):v for k,v in self.udev_properties(device).items()
                    if k.startswith('ID_FS_')}
        pools=zfs_pools(names,identity,labels)
        if names!=self.zfs_kernel_names():
            raise ValueError('ZFS imported pool set changed during discovery')
        return pools

    @staticmethod
    def zfs_mount_members(mount, pools):
        name=mount.source.partition('/')[0].partition('@')[0]
        if name not in pools:
            raise ValueError('imported ZFS dataset cannot be bound to physical ancestry')
        return {leaf for member in pools[name]['members'] for leaf in member['leaves']}

    def topology(self) -> tuple[set[str],set[str],list[str]]:
        active, system, problems = set(), set(), []
        self.complex_mount_members=set()
        self.swap_members=set()
        self.swap_sources=[]
        self.topology_generation=None
        self.topology_config_generation=None
        self.topology_complete=False
        self.zfs_ownership={}
        self.stack_status_cache={}
        self.inactive_context = None
        self.inactive_context_error = None
        reading_swap = False
        try:
            # Refuse known containers; mount visibility plus O_EXCL is required.
            if Path('/.dockerenv').exists() or Path('/run/.containerenv').exists():
                problems.append('container host-storage visibility is not proven')
            try:
                if (self.proc/'self/ns/mnt').stat().st_ino != (self.proc/'1/ns/mnt').stat().st_ino:
                    problems.append('mount namespace differs from PID 1')
            except OSError:
                problems.append(MOUNT_NAMESPACE_UNVERIFIED)
            raw_mounts=(self.proc/'self/mountinfo').read_text()
            mounts = parse_mountinfo(raw_mounts)
            if not any(str(m.mount_point)=='/' for m in mounts):
                raise ValueError('root mount is not visible')
            endpoints = defaultdict(set)
            for node in self.sys_class.iterdir():
                if dev := text(node/'dev'):
                    endpoints[dev].add(node.resolve())
            # A mounted or swap endpoint must resolve to one canonical kernel path.
            bydev = {dev: next(iter(paths)).name for dev, paths in endpoints.items() if len(paths) == 1}
            ambiguous_endpoints = {dev: ', '.join(str(path) for path in sorted(paths))
                                   for dev, paths in endpoints.items() if len(paths) > 1}
            try:
                self.zfs_ownership=self.imported_zfs(bydev)
            except (OSError, ValueError, RuntimeError) as error:
                problems.append(ZFS_PRIVILEGE_PENDING if os.geteuid()!=0 else f'imported ZFS membership unresolved: {error}')
            active |= {leaf for pool in self.zfs_ownership.values()
                       for member in pool['members'] for leaf in member['leaves']}
            memory_fs = {'proc','sysfs','devtmpfs','devpts','tmpfs','ramfs','rootfs','cgroup','cgroup2',
                         'securityfs','debugfs','tracefs','pstore','configfs','mqueue','hugetlbfs','fusectl',
                         'bpf','autofs','efivarfs','rpc_pipefs','binfmt_misc','selinuxfs'}
            # Protect mounts containing essential paths AND mounts inside OS-only
            # trees. /var itself is exact-only: ordinary /var/home data is allowed.
            protected={Path(p) for p in ('/boot','/usr','/etc','/bin','/sbin','/lib','/lib64','/sysroot',
                                        '/var/lib','/var/log','/var/cache','/var/spool','/var/tmp')}
            essential=protected|{Path('/'),Path('/var')}
            try:
                protected |= {p.resolve(strict=False) for p in protected}-{Path('/')}
                essential |= {p.resolve(strict=False) for p in essential}
            except RuntimeError as error:
                raise ValueError('essential system path alias unresolved') from error
            essential_mounts={max((m for m in mounts if p==m.mount_point or m.mount_point in p.parents),key=lambda m:len(m.mount_point.parts)).mount_point for p in essential}
            lines={};overlay_records={}
            for line in raw_mounts.splitlines():
                for mount in parse_mountinfo(line):
                    lines[mount]=line
                    if mount.filesystem=='overlay':
                        overlay_records.setdefault(mount,set()).add(line.split(' - ',1)[1])
            def path_members(path,seen,expected_device=None):
                resolved=path.resolve(strict=True)
                candidates=[m for m in mounts if resolved==m.mount_point or m.mount_point in resolved.parents]
                if not candidates:raise ValueError('backing path has no visible mount')
                depth=max(len(m.mount_point.parts) for m in candidates)
                matches=set(m for m in candidates if len(m.mount_point.parts)==depth)
                if len(matches)!=1:raise ValueError('backing path mount is ambiguous')
                mount = matches.pop()
                if expected_device is not None and mount.major_minor != expected_device:
                    raise ValueError('swap file device does not match its visible mount')
                return members_for(mount,seen)
            def members_for(mount,seen=()):
                if mount in seen:raise ValueError('overlay backing mount cycle or detached layer without proof')
                if mount.filesystem in memory_fs:return set()
                if mount.filesystem=='overlay':
                    if len(overlay_records[mount])!=1:raise ValueError('conflicting overlay backing records')
                    layers,flags=overlay_layers(lines[mount])
                    image=composefs_image(mount,lines[mount],layers,flags,self.proc)
                    members=path_members(image,(*seen,mount)) if image is not None else set()
                    for kind,path in layers:
                        if image is not None and kind=='lower':continue  # OS-attested detached metadata image
                        try:members |= path_members(path,(*seen,mount))
                        except (OSError,ValueError) as error:raise ValueError(f'{kind} layer {path}: {error}') from error
                    return members
                if mount.major_minor in ambiguous_endpoints:
                    raise ValueError(f'ambiguous block ancestry for {mount.major_minor}: '
                                     f'{ambiguous_endpoints[mount.major_minor]}')
                if mount.filesystem=='btrfs':
                    resolver=StorageTargetResolver(sys_class_block=self.sys_class,sys_fs_btrfs=self.sys_fs_btrfs)
                    members=resolver._mount_leaves_with_source(mount)[0]
                    source_block=resolver._mount_block_name(mount)[0]
                    device_sets=[list((fs/'devices').iterdir()) for fs in self.sys_fs_btrfs.iterdir()
                                 if (fs/'devices'/source_block).exists()]
                    if len(device_sets)!=1:raise ValueError('Btrfs membership changed during discovery')
                    if len(device_sets[0])!=1:self.complex_mount_members |= members
                    return members
                if mount.filesystem=='zfs':
                    return self.zfs_mount_members(mount,self.zfs_ownership)
                name=bydev.get(mount.major_minor)
                if name:return self.leaves(name)
                if mount.filesystem in {'nfs','nfs4','cifs','smb3','9p'}:return set()
                raise ValueError('physical membership unresolved')
            for mount in mounts:
                is_system=mount.mount_point in essential_mounts or any(p==mount.mount_point or p in mount.mount_point.parents for p in protected)
                # These session endpoints export files; they do not own a block
                # filesystem. Never exempt a portal at a protected OS destination.
                parts=mount.mount_point.parts
                portal=(len(parts)==5 and parts[1:3]==('run','user') and parts[3].isdigit()
                        and (mount.filesystem,parts[4]) in {('fuse.portal','doc'),('fuse.gvfsd-fuse','gvfs')})
                if portal and not is_system:continue
                try:members=members_for(mount)
                except (OSError,ValueError,RuntimeError) as error:
                    if mount.filesystem=='zfs' and ZFS_PRIVILEGE_PENDING in problems:
                        continue  # privileged readiness must resolve every imported pool and mount
                    problems.append(f'{mount.filesystem} mount {mount.mount_point}: {error}')
                    continue  # retain positive ancestry from every other mount
                active |= members
                if is_system:system |= members
            reading_swap = True
            swap_text=(self.proc/'swaps').read_text()
            swaps = swap_text.splitlines()
            if not swaps or swaps[0].split() != ['Filename','Type','Size','Used','Priority']:
                raise ValueError('swap inventory header unavailable')
            for row in swaps[1:]:
                fields = row.split()
                if not fields:
                    continue
                if len(fields) != 5 or fields[1] not in ('file','partition'):
                    raise ValueError('swap inventory entry is unresolved')
                size, used, priority = map(int, fields[2:])
                if size <= 0 or not 0 <= used <= size:
                    raise ValueError('swap inventory size is invalid')
                path = Path(re.sub(r'\\([0-7]{3})',lambda m:chr(int(m[1],8)),fields[0]))
                st = path.stat()
                key = f'{os.major(st.st_rdev if stat.S_ISBLK(st.st_mode) else st.st_dev)}:{os.minor(st.st_rdev if stat.S_ISBLK(st.st_mode) else st.st_dev)}'
                source = dict(path=str(path), device=key, size_kib=size, priority=priority,
                              node_device=st.st_dev, node_inode=st.st_ino)
                if stat.S_ISREG(st.st_mode):
                    if fields[1] != 'file':
                        raise ValueError('swap file type differs from kernel inventory')
                    members=path_members(path,(),expected_device=key)
                    source.update(kind='file', private=st.st_uid==0 and not st.st_mode&0o077)
                elif stat.S_ISBLK(st.st_mode):
                    if fields[1] != 'partition':
                        raise ValueError('swap block type differs from kernel inventory')
                    if key in ambiguous_endpoints:
                        raise ValueError(f'ambiguous swap ancestry for {key}: {ambiguous_endpoints[key]}')
                    if key not in bydev:raise ValueError('swap physical membership unresolved')
                    name=bydev[key]
                    source.update(kind='partition', endpoint=name,
                                  private=st.st_uid==0 and not st.st_mode&0o007)
                    if name.startswith('zram'):
                        backing=text(self.sys_class/name/'backing_dev')
                        if backing=='none':
                            if text(self.sys_class/name/'backing_dev') != backing:
                                raise ValueError('zram backing changed during discovery')
                            source.update(kind='zram_memory', members=[])
                            self.swap_sources.append(source)
                            continue
                        if not backing:raise ValueError('zram backing membership unavailable')
                        backing_path=Path(backing)
                        if not backing_path.is_absolute():backing_path=self.dev_root/backing
                        info=backing_path.stat()
                        if not stat.S_ISBLK(info.st_mode):raise ValueError('zram backing is not a block device')
                        key=f'{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}'
                        if key not in bydev:raise ValueError('zram backing membership unresolved')
                        name=bydev[key]
                        source.update(kind='zram_writeback', backing_device=key)
                        if text(self.sys_class/source['endpoint']/'backing_dev') != backing:
                            raise ValueError('zram backing changed during discovery')
                    members=self.leaves(name)
                else:
                    raise ValueError('swap endpoint is not a regular file or block device')
                if not members:
                    raise ValueError('swap physical membership unresolved')
                source['members'] = [dict(name=name, device=(self.sys_class/name/'dev').read_text().strip(),
                                          sysfs=str((self.sys_class/name).resolve(strict=True))) for name in sorted(members)]
                after = path.stat()
                if ((st.st_dev, st.st_ino, st.st_rdev, st.st_uid, st.st_mode)
                        != (after.st_dev, after.st_ino, after.st_rdev, after.st_uid, after.st_mode)):
                    raise ValueError('swap endpoint changed during discovery')
                self.swap_sources.append(source)
                active |= members; system |= members; self.swap_members |= members
            # Swap usage changes during ordinary paging. Bind configuration and
            # ancestry, not volatile occupancy, to the authorization generation.
            self.topology_config_generation=self.mount_swap_generation(raw_mounts,swap_text)
            if self.topology_config_generation != self.mount_swap_generation(
                    (self.proc/'self/mountinfo').read_text(), (self.proc/'swaps').read_text()):
                raise ValueError('mount or swap configuration changed during discovery')
            self.topology_generation=hashlib.sha256(json.dumps(
                [self.topology_config_generation,self.swap_sources],sort_keys=True).encode()).hexdigest()
        except (OSError, ValueError) as error:
            if reading_swap and isinstance(error, PermissionError) and os.geteuid() != 0:
                problems.append(SWAP_PRIVILEGE_PENDING)
            else:
                problems.append(str(error))
        self.topology_complete=not problems
        return active, system, problems

    @staticmethod
    def block_partitions(node):
        return [c for c in sorted(node.resolve(strict=True).iterdir()) if (c/'partition').is_file()]

    def shared_holders(self, node: Path, cache=None) -> list[dict]:
        """Follow reciprocal kernel ownership from a whole disk through supported stacks."""
        cache={} if cache is None else cache
        proofs={}
        visiting=set()
        visited=set()

        def links(directory):
            linked={}
            for item in sorted(directory.iterdir()):
                target=item.resolve(strict=True)
                if not item.is_symlink() or target!=(self.sys_class/item.name).resolve(strict=True):
                    raise ValueError('block topology link is not kernel-consistent')
                linked[item.name]=target
            return linked

        def platform_proof(mapped, slaves):
            if (mapped/'md').is_dir():
                return dict(kind='md',**md_status(mapped,slaves))
            uuid=text(mapped/'dm/uuid')
            if uuid.startswith('CRYPT-LUKS') and len(slaves)==1:
                return dict(kind='crypt',**crypt_status(mapped))
            if uuid.startswith('LVM-') and slaves:
                return dict(kind='lvm',**lvm_status(mapped))
            raise ValueError('unsupported or ambiguous storage holder')

        def walk(base, depth):
            if depth>32 or base.name in visiting:
                raise ValueError('block ownership graph is cyclic or too deep')
            if base.name in visited:
                return
            visiting.add(base.name)
            for partition in self.block_partitions(base):
                walk(partition,depth+1)
            holders=links(base/'holders')
            for name,mapped in holders.items():
                slaves=links(mapped/'slaves')
                if slaves.get(base.name)!=base or any(links(slave/'holders').get(name)!=mapped for slave in slaves.values()):
                    raise ValueError('nonreciprocal kernel block ownership')
                key=(str(mapped),tuple((n,str(p),text(p/'dev')) for n,p in slaves.items()))
                if key not in cache:
                    first=platform_proof(mapped,slaves)
                    if links(mapped/'slaves')!=slaves or first!=platform_proof(mapped,slaves):
                        raise ValueError('storage ownership changed during discovery')
                    cache[key]=first
                if node.name not in self.leaves(name):
                    raise ValueError('storage holder physical ancestry mismatch')
                proofs[(name,base.name)]=dict(mapping=name,backing=base.name,
                                             slaves=[list(entry) for entry in key[1]],**cache[key])
                walk(mapped,depth+1)
            if links(base/'holders')!=holders:
                raise ValueError('storage holder links changed during discovery')
            visiting.remove(base.name)
            visited.add(base.name)

        base=node.resolve(strict=True)
        if links(base/'slaves'):
            raise ValueError('whole-device target has aggregated storage dependencies')
        walk(base,0)
        return [proofs[key] for key in sorted(proofs)]

    def inactive_ownership_context(self):
        """One host-wide, read-only cross-check per discovery, only when needed."""
        if self.inactive_context_error is not None:
            raise ValueError(self.inactive_context_error)
        if self.inactive_context is not None:
            return self.inactive_context
        try:
            if os.geteuid() != 0 or not self.topology_complete:
                raise ValueError('authoritative privileged host ownership is unavailable')
            if self.zfs_kernel_names(prove_empty=True) != set(self.zfs_ownership):
                raise ValueError('imported ZFS pool inventory changed or is incomplete')
            def kernel_partitions():
                return [(fields[-1], ':'.join(fields[:2]))
                        for line in (self.proc/'partitions').read_text().splitlines()
                        if len(fields := line.split()) == 4 and all(f.isdecimal() for f in fields[:3])]

            def mappings():
                names = sorted((node.name, text(node/'dev')) for node in self.sys_class.iterdir()
                               if node.name.startswith('dm-') or (node/'dm').is_dir())
                partition_names = sorted((name, device) for name, device in kernel_partitions()
                                         if name.startswith('dm-'))
                if names != partition_names:
                    raise ValueError('device-mapper sysfs and kernel partition inventories disagree')
                return names
            names = mappings()
            mapper_leaves = set()
            detached_mappings = []
            for name, device in names:
                node = (self.sys_class/name).resolve(strict=True)
                if node.name != name or not (node/'dm').is_dir() or text(node/'dev') != device:
                    raise ValueError('device-mapper inventory is incomplete')
                slaves = sorted((node/'slaves').iterdir())
                if not slaves:
                    raise ValueError('device-mapper dependencies are unavailable')
                missing = []
                for slave in slaves:
                    if not slave.is_symlink():
                        raise ValueError('device-mapper dependency is not a kernel link')
                    try:
                        backing = slave.resolve(strict=True)
                    except FileNotFoundError:
                        missing.append(dict(endpoint=slave.name, path=str(slave.resolve(strict=False))))
                        continue
                    holder = backing/'holders'/name
                    if (backing != (self.sys_class/slave.name).resolve(strict=True)
                            or not holder.is_symlink() or holder.resolve(strict=True) != node):
                        raise ValueError('device-mapper dependencies are nonreciprocal')
                if missing:
                    # A wholly detached, unheld LVM mapping may survive a
                    # removed disk. Prove its exact absent kernel deps rather
                    # than guessing from the names of dangling sysfs links.
                    if len(missing) != len(slaves) or any((node/'holders').iterdir()):
                        raise ValueError(f'{name}: partially detached or held device-mapper ownership is unresolved')
                    proof = lvm_dependencies(node)
                    if proof['device'] != device or len(proof['dependencies']) != len(missing):
                        raise ValueError(f'{name}: detached LVM dependency inventory disagrees with kernel links')
                    detached_mappings.append(dict(mapping=name, missing_links=missing, **proof))
                else:
                    mapper_leaves.update(self.leaves(name))
                if slaves != sorted((node/'slaves').iterdir()):
                    raise ValueError('device-mapper dependencies changed during discovery')
            if names != mappings() or self.zfs_kernel_names(prove_empty=True) != set(self.zfs_ownership):
                raise ValueError('storage ownership inventory changed during discovery')
            labels = defaultdict(set)
            devices = defaultdict(set)
            for node in self.sys_class.iterdir():
                canonical = node.resolve(strict=True)
                device = text(node/'dev')
                if not device:
                    raise ValueError('kernel block inventory is incomplete')
                devices[device].add(str(canonical))
                label = self.member_label(node)
                if label.get('TYPE') == 'LVM2_member' and label.get('UUID'):
                    labels['lvm', label['UUID']].add(str(canonical))
                elif label.get('TYPE') == 'zfs_member' and label.get('UUID_SUB'):
                    labels['zfs', label['UUID_SUB']].add(str(canonical))
            if detached_mappings:
                if not self.sys_dev_block.is_dir():
                    raise ValueError('kernel device-number inventory unavailable for detached LVM ownership')
                def absent(path):
                    try:
                        path.lstat()
                    except FileNotFoundError:
                        return True
                    return False
                for proof in detached_mappings:
                    present_numbers = set(devices) | {device for _, device in kernel_partitions()}
                    for dependency in proof['dependencies']:
                        if dependency in present_numbers or not absent(self.sys_dev_block/dependency):
                            raise ValueError(f"{proof['mapping']}: detached LVM dependency {dependency} is present or ambiguous")
                    node = (self.sys_class/proof['mapping']).resolve(strict=True)
                    missing = [dict(endpoint=slave.name, path=str(slave.resolve(strict=False)))
                               for slave in sorted((node/'slaves').iterdir())
                               if slave.is_symlink() and absent(slave.resolve(strict=False))
                               and absent(self.sys_class/slave.name)]
                    observed = lvm_dependencies(node)
                    if (missing != proof['missing_links'] or any((node/'holders').iterdir())
                            or observed != {key:proof[key] for key in ('device', 'uuid', 'event', 'dependencies')}):
                        raise ValueError(f"{proof['mapping']}: detached LVM ownership changed during discovery")
                    present_numbers = {device for _, device in kernel_partitions()}
                    if any(dependency in present_numbers or not absent(self.sys_dev_block/dependency)
                           for dependency in proof['dependencies']):
                        raise ValueError(f"{proof['mapping']}: detached LVM dependency reappeared during discovery")
            if self.topology_config_generation != self.mount_swap_generation(
                    (self.proc/'self/mountinfo').read_text(), (self.proc/'swaps').read_text()):
                raise ValueError('mount or swap ownership changed during discovery')
            if names != mappings() or self.zfs_kernel_names(prove_empty=True) != set(self.zfs_ownership):
                raise ValueError('storage ownership inventory changed during discovery')
            self.inactive_context = (mapper_leaves, labels, devices, detached_mappings)
            return self.inactive_context
        except (OSError, ValueError, RuntimeError) as error:
            self.inactive_context_error = str(error)
            raise ValueError(str(error)) from error

    def inactive_member_proofs(self, disk, endpoints):
        """Prove absence of local active ownership for unclaimed physical members."""
        candidates = [(endpoint, self.member_label(endpoint)) for endpoint in endpoints]
        candidates = [(endpoint, label) for endpoint, label in candidates if label.get('TYPE') in INACTIVE_SIGNATURES]
        if not candidates:
            return []
        mapper_leaves, labels, devices, detached_mappings = self.inactive_ownership_context()
        if disk.name in mapper_leaves:
            raise ValueError('device-mapper owns this physical drive')
        imported_guids = {pool['guid'] for pool in self.zfs_ownership.values()}
        imported_vdevs = {member['guid'] for pool in self.zfs_ownership.values() for member in pool['members']}
        proofs = []
        for endpoint, label in candidates:
            identity = inactive_member_identity(label)
            key = (identity['kind'], identity.get('vdev_guid', identity['uuid']))
            canonical = endpoint.resolve(strict=True)
            device = text(endpoint/'dev')
            if labels[key] != {str(canonical)} or devices[device] != {str(canonical)}:
                raise ValueError(f'{endpoint.name}: ambiguous inactive storage member identity')
            if identity['kind'] == 'zfs' and (identity['uuid'] in imported_guids
                                             or identity['vdev_guid'] in imported_vdevs):
                raise ValueError(f'{endpoint.name}: ZFS label belongs to an imported pool')
            proofs.append(dict(**identity, **self.inactive_endpoint_identity(endpoint),
                               ownership_state='verified_inactive', qualified=True))
            if detached_mappings:
                proofs[-1]['detached_mapper_dependencies'] = detached_mappings
        return proofs

    def inactive_endpoint_identity(self, endpoint):
        canonical = endpoint.resolve(strict=True)
        device = (canonical/'dev').read_text().strip()
        size = int((canonical/'size').read_text())
        start = int((canonical/'start').read_text()) if (canonical/'partition').is_file() else None
        if (not re.fullmatch(r'[0-9]+:[0-9]+', device) or size <= 0 or (start is not None and start < 0)
                or canonical != (self.sys_class/endpoint.name).resolve(strict=True)):
            raise ValueError(f'{endpoint.name}: inactive member geometry or kernel ancestry unavailable')
        return dict(endpoint=endpoint.name, device=device, sysfs=str(canonical),
                    size_sectors=size, start_sector=start)

    def verify_inactive_signature(self, endpoint, proof):
        """Read the exact member label directly before opening an execution claim."""
        path = self.dev_root/endpoint.name
        before = path.lstat()
        def matches(info):
            return (stat.S_ISBLK(info.st_mode)
                    and f'{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}' == proof['device'])
        geometry = self.inactive_endpoint_identity(endpoint)
        if not matches(before) or any(proof.get(key) != value for key, value in geometry.items()):
            raise ValueError(f'{endpoint.name}: inactive member block identity changed')
        label = inactive_member_identity(block_signature(path))
        after = path.lstat()
        if (not matches(after) or (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino)
                or self.inactive_endpoint_identity(endpoint) != geometry
                or label != {key: proof.get(key) for key in label}):
            raise ValueError(f'{endpoint.name}: inactive member label or endpoint changed')

    def stack_signatures(self, endpoints, holder_proofs, storage_ownership, *, probe=False):
        qualified={(p['backing'],p['kind']) for p in holder_proofs}
        qualified|={(m['endpoint'],'zfs') for p in storage_ownership
                    if p['qualified'] and p.get('ownership_state') != 'verified_inactive' for m in p['members']}
        inactive = {p['endpoint']: p for p in inactive_members(storage_ownership)}
        if set(inactive) - {endpoint.name for endpoint in endpoints}:
            yield 'Inactive member endpoint disappeared during discovery'
        kinds={'linux_raid_member':'md','LVM2_member':'lvm','zfs_member':'zfs'}
        for endpoint in endpoints:
            props=self.udev_properties(text(endpoint/'dev'))
            fs=props.get('ID_FS_TYPE','')
            proof = inactive.get(endpoint.name)
            if proof is not None:
                if kinds.get(fs) != proof['kind']:
                    yield f'{endpoint.name}: inactive member signature changed'
                elif probe:
                    self.verify_inactive_signature(endpoint, proof)
                continue
            if probe and not fs:
                fs=block_signature(self.dev_root/endpoint.name).get('TYPE','')
            if 'raid_member' in fs and fs!='linux_raid_member' or fs in ('bcache','mpath','DM_multipath'):
                yield f'{endpoint.name}: unsupported storage-stack member signature'
            if fs in kinds and (endpoint.name,kinds[fs]) not in qualified:
                yield f'{endpoint.name}: {fs} ownership is unresolved or unsupported'

    def sensors(self, node: Path) -> list[dict]:
        result = []
        try:
            device = (node/'device').resolve(strict=True)
        except OSError:
            return result
        for monitor in sorted(self.hwmon.glob('hwmon*')):
            try:
                monitor.resolve(strict=True).relative_to(device)
            except (OSError, ValueError):
                continue
            name = text(monitor/'name')
            if not looks_like_storage_hwmon(name, monitor):
                continue
            for path in sorted(monitor.glob('temp*_input')):
                result.append(dict(path=str(path.resolve()), label=sensor_label(path),
                                   critical_path=str(path.with_name(path.name.replace('_input','_crit')).resolve()),
                                   low_critical_path=str(path.with_name(path.name.replace('_input','_lcrit')).resolve()),
                                   warning_path=str(path.with_name(path.name.replace('_input','_max')).resolve()),
                                   association='exact_sysfs_device_ancestor'))
        return result

    def check_btrfs(self, row: dict) -> None:
        """Inspect selected backing endpoints during authoritative readiness only."""
        from .lvs_storage_thermal_btrfs import probe_endpoint

        identity = row['identity']
        disk = self.sys_class / identity['name']
        proofs=row.get('holder_proofs',())
        mappings={proof['mapping'] for proof in proofs}
        open_crypt={proof['backing'] for proof in proofs if proof.get('kind','crypt')=='crypt'}

        def endpoints():
            root = disk.resolve(strict=True)
            if str(root) != identity['sysfs']:
                raise ValueError('physical ancestry changed during Btrfs inspection')
            if text(disk/'queue/zoned') not in ('', 'none'):
                raise ValueError('zoned filesystem membership cannot be verified by the conventional Btrfs probe')
            nodes=[root,*self.block_partitions(root)]
            for name in sorted(mappings):
                mapped=(self.sys_class/name).resolve(strict=True)
                nodes.extend([mapped,*self.block_partitions(mapped)])
            result = []
            for node in nodes:
                major, minor = map(int, (node/'dev').read_text().split(':'))
                size = int((node/'size').read_text()) * 512
                start = int((node/'start').read_text()) if (node/'partition').is_file() else None
                if size <= 0 or (start is not None and start < 0):
                    raise ValueError('invalid block geometry during Btrfs inspection')
                fs = next((line.removeprefix('E:ID_FS_TYPE=') for line in
                           text(self.udev/f'b{major}:{minor}').splitlines()
                           if line.startswith('E:ID_FS_TYPE=')), '')
                if fs == 'crypto_LUKS' and node.name not in open_crypt:
                    raise ValueError('Btrfs membership cannot be checked inside an unopened LUKS device')
                result.append((node, os.makedev(major, minor), size, fs == 'btrfs', start))
            if result[0][1:3] != (os.makedev(identity['major'], identity['minor']), identity['size_bytes']):
                raise ValueError('physical identity or geometry changed during Btrfs inspection')
            return result

        observed = endpoints()
        if row.get('access_mode') == 'shared_readonly_opt_in':
            issues = list(self.stack_signatures([entry[0] for entry in observed], proofs,
                                                row.get('storage_ownership', ()), probe=True))
            if issues:
                raise ValueError('; '.join(issues))
        for node, device, size, expected_btrfs, _ in observed:
            try:
                probe_endpoint(self.dev_root/node.name, device, size, expected_btrfs=expected_btrfs)
            except (OSError, ValueError) as exc:
                raise ValueError(f'{node.name}: {exc}') from exc
        if observed != endpoints() or (mappings and self.shared_holders(disk) != proofs):
            raise ValueError('partition or storage ancestry changed during Btrfs inspection')

    def discover(self, *, access_mode='exclusive') -> list[dict]:
        if access_mode not in ('exclusive','shared_readonly_opt_in'):raise ValueError('unsupported access contract')
        shared=access_mode=='shared_readonly_opt_in'
        active, system, topology_problems = self.topology()
        records = []
        for node in sorted(self.sys_class.iterdir()):
            if (node/'partition').exists():
                continue  # whole devices displayed; partitions still participate in topology
            name = node.name; canonical = str(node.resolve())
            dev = text(node/'dev'); props = self.udev_properties(dev)
            entry = build_storage_device_entry(node)
            serial = clean_storage_value(text(node/'device/serial') or props.get('ID_SERIAL_SHORT',''))
            wwn = clean_storage_value(text(node/'wwid') or text(node/'device/wwid') or props.get('ID_WWN','')).lower()
            usb = '/usb' in canonical or props.get('ID_BUS')=='usb'
            virtual = '/virtual/' in canonical or name.startswith(('loop','ram','zram','dm-','md','nbd','rbd','sr'))
            raid_drivers={'megaraid_sas','hpsa','smartpqi','aacraid','cciss','3w-9xxx','3w-sas','arcmsr','hptiop','pmcraid'}
            controller_raid=any((p/'driver').is_symlink() and (p/'driver').resolve().name in raid_drivers for p in node.resolve().parents)
            virtual=virtual or controller_raid or bool(text(node/'device/raid_level'))
            removable = text(node/'removable')
            transport = ('usb' if usb else 'nvme' if name.startswith('nvme') else
                         'sata' if re.search(r'/ata\d+/',canonical) else
                         'sas' if '/end_device-' in canonical and '/port-' in canonical else 'unknown')
            # Positive direct ATA / SAS end-device topology, not controller/model guesses.
            direct = transport in ('sata','sas') and not any(s in canonical.lower() for s in ('/raid','/virtual/','/usb'))
            if transport=='sas':
                ends=[p for p in node.resolve().parents if p.name.startswith('end_device-')]
                direct=direct and any(text(p/'sas_device'/p.name/'sas_address') for p in ends)
            rotating = text(node/'queue/rotational')
            drive_class = 'nvme' if transport=='nvme' else 'hdd' if rotating=='1' else 'ssd' if rotating=='0' else 'unknown'
            stable = f'wwn:{wwn}' if wwn else f'serial:{transport}:{serial}' if serial else ''
            reasons = list(topology_problems)
            if not stable: reasons.append('authoritative serial/WWN unavailable')
            if removable != '0': reasons.append('removable/internal classification uncertain or removable')
            if virtual or usb: reasons.append('virtual/USB backend has no execution proof')
            if not shared and drive_class != 'hdd': reasons.append('only inactive physical HDD execution is approved')
            nvme_direct=False
            if shared and transport=='nvme':
                match=re.fullmatch(r'(nvme[0-9]+)n[0-9]+',name)
                controller=self.sys_class.parent/'nvme'/match[1] if match else None
                try:
                    if controller is not None and controller.is_symlink():
                        resolved=controller.resolve(strict=True)
                        namespaces=[p for p in resolved.iterdir() if re.fullmatch(r'nvme[0-9]+n[0-9]+',p.name)]
                        nvme_direct=(namespaces==[node.resolve(strict=True)] and text(resolved/'transport')=='pcie')
                except (OSError, RuntimeError):
                    reasons.append('NVMe controller enumeration failed for this target')
                if not nvme_direct:reasons.append('single-namespace local PCIe NVMe controller mapping not proven')
            if not (direct or shared and nvme_direct and not virtual and not usb): reasons.append('independent physical ATA/SAS end-device path not proven')
            holder_proofs=[]
            storage_ownership=[p for p in self.zfs_ownership.values()
                               if any(name in m['leaves'] for m in p['members'])]
            try:
                related=[node,*self.block_partitions(node)]
                if shared and not virtual and not usb:
                    try:
                        holder_proofs=self.shared_holders(node,self.stack_status_cache)
                        for mapping in sorted({proof['mapping'] for proof in holder_proofs}):
                            endpoint=self.sys_class/mapping
                            related.extend([endpoint,*self.block_partitions(endpoint)])
                    except (OSError,ValueError,RuntimeError) as error:reasons.append('storage ownership unqualified: '+str(error))
                elif any(list((c/'holders').iterdir()) or ((c/'slaves').is_dir() and list((c/'slaves').iterdir())) for c in related):
                    reasons.append('active or aggregated storage ownership')
                if (node/'device/raid_level').exists() or (node/'device/raid_component').exists():
                    reasons.append('controller RAID member/volume backend is not approved')
                if (shared and not reasons and not holder_proofs and not storage_ownership
                        and name not in active and name not in system):
                    try:
                        storage_ownership.extend(self.inactive_member_proofs(node, related))
                    except ValueError as error:
                        reasons.append('Inactive storage ownership unresolved: '+str(error))
                reasons.extend(self.stack_signatures(related,holder_proofs,storage_ownership if shared else ()))
                for owner in storage_ownership:
                    if not owner['qualified']:
                        reasons.append(f"ZFS pool {owner['pool']} is unhealthy or undergoing maintenance")
                size = int(text(node/'size'))*512
                logical = int(text(node/'queue/logical_block_size'))
                major,minor = map(int,dev.split(':'))
                if size<=0 or logical<=0: raise ValueError('invalid geometry')
            except (OSError, ValueError, RuntimeError):
                reasons.append('incomplete device geometry/topology');size=0;logical=0;major=minor=-1
            if drive_class not in ('hdd','ssd','nvme'):reasons.append('media class unavailable')
            if shared and name in getattr(self,'complex_mount_members',set()):reasons.append('multi-device filesystem needs separate physical-member qualification')
            approval=getattr(self,'system_approval',None)
            authorized=(shared and approval is not None and stable in approval['device_ids'])
            if name in system and not authorized or name in active and not shared: reasons.append('mounted/system/swap device is active')
            if authorized and name in self.swap_members and not approval['swap']:
                reasons.append('disk-backed swap requires separate explicit qualification/authorization')
            swap_sources = [source for source in self.swap_sources
                            if any(member['name'] == name for member in source['members'])]
            if authorized and approval.get('runtime_mode') == TRANSIENT_MODE:
                if any(source['kind'] not in ('file','partition') for source in swap_sources):
                    reasons.append('disk-backed zram writeback is outside the transient swap qualification')
                if any(source['members'] and not source['private'] for source in self.swap_sources):
                    reasons.append('disk-backed swap storage requires trusted ownership and private permissions')
            path = self.dev_root/name
            if not os.access(path,os.R_OK): reasons.append('read permission unavailable; no automatic permission changes')
            identity = dict(device_id=stable or f'unresolved:{dev}:{name}', name=name, path=str(path),
                            sysfs=canonical, major=major, minor=minor, size_bytes=size,
                            logical_sector=logical, serial=serial, wwn=wwn)
            if shared:
                try:
                    endpoint=os.lstat(path);identity.update(node_device=endpoint.st_dev,node_inode=endpoint.st_ino)
                except OSError:reasons.append('shared canonical device endpoint unavailable')
            proof=dict(approval,topology_generation=self.topology_generation,physical_id=identity['device_id'],
                       swap_sources=swap_sources) if authorized and name in system else {}
            records.append(dict(access_mode=access_mode,system_authorization=proof,mounted_or_active=True if name in active else False if self.topology_complete else None,device_id=identity['device_id'], identity=identity, model=entry['Model'],
                                transport=transport, drive_class=drive_class, internal=removable=='0' and not usb and not virtual,
                                excluded_automatic=usb or virtual, system_drive=True if name in system else False if self.topology_complete else None, topology_complete=self.topology_complete, classification_status='confirmed' if self.topology_complete else 'incomplete', holder_proofs=holder_proofs,
                                storage_ownership=storage_ownership,
                                privileged_topology_pending=bool(set(topology_problems)&{ZFS_PRIVILEGE_PENDING,SWAP_PRIVILEGE_PENDING})
                                and set(topology_problems)<={MOUNT_NAMESPACE_UNVERIFIED,ZFS_PRIVILEGE_PENDING,SWAP_PRIVILEGE_PENDING},
                                mount_namespace_unverified_only=topology_problems == [MOUNT_NAMESPACE_UNVERIFIED],
                                eligible=not reasons, reasons=reasons, sensors=self.sensors(node)))
        for index, reasons in physical_identity_conflicts(records).items():
            records[index]['eligible'] = False
            records[index]['reasons'].extend(reasons)
        return records

    def revalidate(self, expected: dict) -> dict:
        mode=expected.get('access_mode','exclusive')
        rows=self.discover(access_mode=mode) if mode!='exclusive' else self.discover()
        matches = [r for r in rows if r['device_id']==expected['device_id']]
        if (len(matches)!=1 or not matches[0]['eligible'] or matches[0]['identity']!=expected['identity']
                or matches[0].get('holder_proofs',[])!=expected.get('holder_proofs',[])
                or matches[0].get('storage_ownership',[])!=expected.get('storage_ownership',[])
                or matches[0].get('system_authorization',{})!=expected.get('system_authorization',{})):
            raise ValueError('device identity, permissions or active topology changed')
        return matches[0]

    def output_safe(self, path: Path, records: list[dict]):
        """Reports may not be stored on a selected target; no content is opened."""
        path=Path(path).resolve()
        while not path.exists():path=path.parent
        candidates=[m for m in parse_mountinfo((self.proc/'self/mountinfo').read_text())
                    if path==m.mount_point or m.mount_point in path.parents]
        if not candidates:raise ValueError('results filesystem cannot be identified')
        mount=max(candidates,key=lambda m:len(m.mount_point.parts))
        if mount.filesystem in ('tmpfs','ramfs','rootfs'):return
        if mount.filesystem=='zfs':
            bydev={text(n/'dev'):n.name for n in self.sys_class.iterdir() if text(n/'dev')}
            leaves=self.zfs_mount_members(mount,self.imported_zfs(bydev))
        else:
            resolver=StorageTargetResolver(sys_class_block=self.sys_class,sys_fs_btrfs=self.sys_fs_btrfs)
            leaves=resolver._mount_leaves_with_source(mount)[0]
        overlap = leaves & {r['identity']['name'] for r in records}
        if overlap:
            approval=getattr(self,'system_approval',None)
            config=getattr(self,'system_config',None)
            authorized_system = {r['identity']['name'] for r in records if r.get('system_drive') is True
                                 and r.get('system_authorization') and r.get('eligible')
                                 and config is not None and r['device_id'] in config.system_device_ids}
            if (approval and approval['colocated'] and config is not None
                    and overlap <= authorized_system and all(selected(r, config) for r in records)):
                from .lvs_storage_thermal_system import ControlBudget
                ControlBudget(len(records)).space(path)
                return
            raise ValueError('result destination is on a selected target')

    def open(self, expected: dict) -> int:
        self.revalidate(expected)
        shared=expected.get('access_mode','exclusive')=='shared_readonly_opt_in'
        # All claims are opened before the first worker starts. Read inactive
        # labels again here, while periodic runtime revalidation remains a
        # kernel/udev ownership and geometry check.
        if shared:
            for proof in inactive_members(expected.get('storage_ownership', [])):
                self.verify_inactive_signature(self.sys_class/proof['endpoint'], proof)
        path=expected['identity']['path']
        before=os.lstat(path) if shared else None
        if shared and (before.st_dev,before.st_ino)!=(expected['identity'].get('node_device'),expected['identity'].get('node_inode')):
            raise ValueError('shared device endpoint differs from readiness')
        fd = os.open(path,os.O_RDONLY|os.O_DIRECT|os.O_CLOEXEC|os.O_NOFOLLOW|(0 if shared else os.O_EXCL))
        try:
            info=os.fstat(fd); identity=expected['identity']
            size=struct.unpack('Q',fcntl.ioctl(fd,0x80081272,bytes(8)))[0]
            logical=struct.unpack('I',fcntl.ioctl(fd,0x1268,bytes(4)))[0]
            flags=fcntl.fcntl(fd,fcntl.F_GETFL)
            if (not stat.S_ISBLK(info.st_mode) or (os.major(info.st_rdev),os.minor(info.st_rdev))!=(identity['major'],identity['minor'])
                    or size!=identity['size_bytes'] or logical!=identity['logical_sector']
                    or flags & os.O_ACCMODE != os.O_RDONLY or not flags & os.O_DIRECT):
                raise ValueError('opened descriptor identity/geometry/flags mismatch')
            if shared:
                # Cooperative OFD lock follows the same descriptor through fork/SCM_RIGHTS.
                # It does not freeze filesystems or exclude noncooperating callers.
                fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                named=os.lstat(path)
                if (before.st_dev,before.st_ino)!=(info.st_dev,info.st_ino) or (named.st_dev,named.st_ino)!=(info.st_dev,info.st_ino):
                    raise ValueError('shared device node changed during claim')
            self.revalidate(expected)
            return fd
        except BaseException:
            os.close(fd);raise


def selected(record: dict, config) -> bool:
    if config.selection=='individual':
        return record['device_id'] in config.device_ids
    # Group selection adds only the separately identified system drive. Unknown
    # ancestry remains visible so authoritative readiness can explain blockers.
    if config.access_mode == 'shared_readonly_opt_in' and record.get('system_drive') is True:
        return record['device_id'] in config.system_device_ids
    if record['excluded_automatic'] or not record['internal']:
        return False
    return (config.selection=='all_internal'
            or config.selection=='sata_sas' and record['transport'] in ('sata','sas')
            or config.selection=='nvme' and record['transport']=='nvme'
            or config.selection in ('hdd','ssd') and (record['drive_class']=='hdd' if config.selection=='hdd' else record['drive_class'] in ('ssd','nvme')))


def temperature(record: dict) -> dict:
    def reported_limit(sensor, field):
        path = sensor.get(field)
        return valid_storage_firmware_limit(read_storage_temperature_path(Path(path))) if path else None

    sensors = []
    for source in record['sensors']:
        sensors.append(dict(
            path=source['path'], label=source.get('label'),
            value_c=read_storage_temperature_path(Path(source['path'])),
            critical_c=reported_limit(source, 'critical_path'),
            warning_c=reported_limit(source, 'warning_path'),
            low_critical_c=reported_limit(source, 'low_critical_path'),
        ))

    def aggregate(key, reduce):
        return reduce((s[key] for s in sensors if s[key] is not None), default=None)

    return dict(value_c=aggregate('value_c', max),
                critical_c=aggregate('critical_c', min), warning_c=aggregate('warning_c', min),
                low_critical_c=aggregate('low_critical_c', max),
                complete=bool(sensors) and all(s['value_c'] is not None for s in sensors),
                sensor_readings=sensors)

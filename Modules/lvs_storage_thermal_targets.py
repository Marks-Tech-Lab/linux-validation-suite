"""Passive thermal inventory, conservative topology proof, exclusive descriptor handoff.

No SMART/blkid probes, device writes or privilege changes. Active stack providers
are not implemented; uncertain host topology is a blocker, not an empty set.
"""
from __future__ import annotations

from collections import Counter
import fcntl
import hashlib
import os
from pathlib import Path
import re
import stat
import struct

from .lvs_storage_thermal_crypt import crypt_status
from .lvs_storage_thermal_mounts import overlay_layers, composefs_image

from .lvs_storage_inventory import build_storage_device_entry, clean_storage_value
from .lvs_storage_benchmark_target import parse_mountinfo, StorageTargetResolver
from .lvs_telemetry_storage_sources import (
    looks_like_storage_hwmon,
    read_storage_temperature_path,
    sensor_label,
)

MOUNT_NAMESPACE_UNVERIFIED = 'mount namespace proof unavailable; authorized native-host discovery required'


def text(path: Path, default: str = '') -> str:
    try:
        return path.read_text().strip()
    except (OSError, UnicodeError):
        return default


class ThermalTargets:
    def __init__(self, sys_class=Path('/sys/class/block'), dev_root=Path('/dev'),
                 proc=Path('/proc'), udev=Path('/run/udev/data'), hwmon=Path('/sys/class/hwmon'),
                 sys_fs_btrfs=Path('/sys/fs/btrfs')):
        self.sys_class, self.dev_root, self.proc, self.udev, self.hwmon = map(Path, (sys_class,dev_root,proc,udev,hwmon))
        self.sys_fs_btrfs=Path(sys_fs_btrfs)

    def leaves(self, name: str, seen=()) -> set[str]:
        if name in seen or not (self.sys_class/name).exists():
            raise ValueError('missing/cyclic block topology')
        node = self.sys_class/name
        if (node/'partition').exists():
            return self.leaves(node.resolve().parent.name, (*seen,name))
        children = list((node/'slaves').iterdir())
        if children:
            return set().union(*(self.leaves(c.name, (*seen,name)) for c in children))
        return {name}

    def topology(self) -> tuple[set[str],set[str],list[str]]:
        active, system, problems = set(), set(), []
        self.complex_mount_members=set()
        self.swap_members=set()
        self.topology_generation=None
        self.topology_complete=False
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
            pools=self.proc/'spl/kstat/zfs'
            if pools.is_dir() and any(p.is_dir() for p in pools.iterdir()):
                problems.append('active ZFS pool physical membership has no approved provider')
            if not any(str(m.mount_point)=='/' for m in mounts):
                raise ValueError('root mount is not visible')
            bydev = {text(n/'dev'):n.name for n in self.sys_class.iterdir() if text(n/'dev')}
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
            def path_members(path,seen):
                resolved=path.resolve(strict=True)
                candidates=[m for m in mounts if resolved==m.mount_point or m.mount_point in resolved.parents]
                if not candidates:raise ValueError('backing path has no visible mount')
                depth=max(len(m.mount_point.parts) for m in candidates)
                matches=set(m for m in candidates if len(m.mount_point.parts)==depth)
                if len(matches)!=1:raise ValueError('backing path mount is ambiguous')
                return members_for(matches.pop(),seen)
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
                if mount.filesystem=='btrfs':
                    resolver=StorageTargetResolver(sys_class_block=self.sys_class,sys_fs_btrfs=self.sys_fs_btrfs)
                    members=resolver._mount_leaves_with_source(mount)[0]
                    source_block=resolver._mount_block_name(mount)[0]
                    device_sets=[list((fs/'devices').iterdir()) for fs in self.sys_fs_btrfs.iterdir()
                                 if (fs/'devices'/source_block).exists()]
                    if len(device_sets)!=1:raise ValueError('Btrfs membership changed during discovery')
                    if len(device_sets[0])!=1:self.complex_mount_members |= members
                    return members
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
                    problems.append(f'{mount.filesystem} mount {mount.mount_point}: {error}')
                    continue  # retain positive ancestry from every other mount
                active |= members
                if len(members)>1:self.complex_mount_members |= members
                if is_system:system |= members
            swap_text=(self.proc/'swaps').read_text()
            swaps = swap_text.splitlines()
            for row in swaps[1:]:
                fields = row.split()
                if not fields:
                    continue
                path = Path(re.sub(r'\\([0-7]{3})',lambda m:chr(int(m[1],8)),fields[0]))
                st = path.stat()
                key = f'{os.major(st.st_rdev if stat.S_ISBLK(st.st_mode) else st.st_dev)}:{os.minor(st.st_rdev if stat.S_ISBLK(st.st_mode) else st.st_dev)}'
                if stat.S_ISREG(st.st_mode):
                    members=path_members(path,())
                else:
                    if key not in bydev:raise ValueError('swap physical membership unresolved')
                    name=bydev[key]
                    if name.startswith('zram'):
                        backing=text(self.sys_class/name/'backing_dev')
                        if backing=='none':continue
                        if not backing:raise ValueError('zram backing membership unavailable')
                        backing_path=Path(backing)
                        if not backing_path.is_absolute():backing_path=self.dev_root/backing
                        info=backing_path.stat()
                        if not stat.S_ISBLK(info.st_mode):raise ValueError('zram backing is not a block device')
                        key=f'{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}'
                        if key not in bydev:raise ValueError('zram backing membership unresolved')
                        name=bydev[key]
                    members=self.leaves(name)
                active |= members; system |= members; self.swap_members |= members
            # Swap usage changes during ordinary paging. Bind configuration and
            # ancestry, not volatile occupancy, to the authorization generation.
            swap_identity='\n'.join(' '.join((f[0],f[1],f[2],f[-1]))
                                    for line in swaps[1:] if len(f:=line.split())>=5)
            self.topology_generation=hashlib.sha256((raw_mounts+'\n'+swap_identity).encode()).hexdigest()
        except (OSError, ValueError) as error:
            problems.append(str(error))
        self.topology_complete=not problems
        return active, system, problems

    def shared_holders(self, node: Path) -> list[dict]:
        """Allow only one-to-one crypt holders directly above this disk/partition."""
        related=[node]+[c for c in self.sys_class.iterdir() if (c/'partition').exists() and c.resolve().parent==node.resolve()]
        proofs=[]
        for base in related:
            if (base/'slaves').exists() and list((base/'slaves').iterdir()):raise ValueError('aggregated storage dependency')
            for holder in sorted((base/'holders').iterdir()):
                mapped=self.sys_class/holder.name
                slaves=list((mapped/'slaves').iterdir())
                if (len(slaves)!=1 or slaves[0].name!=base.name or list((mapped/'holders').iterdir())
                        or not holder.name.startswith('dm-')):
                    raise ValueError('unsupported or ambiguous storage holder')
                before=text(mapped/'dm/uuid')
                proof=crypt_status(mapped)
                if text(mapped/'dm/uuid')!=before or proof['uuid']!=before:
                    raise ValueError('crypt mapping changed during discovery')
                if self.leaves(mapped.name)!={node.name}:raise ValueError('crypt physical ancestry mismatch')
                proofs.append(dict(mapping=holder.name,backing=base.name,**proof))
        return proofs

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

    def discover(self, *, access_mode='exclusive') -> list[dict]:
        if access_mode not in ('exclusive','shared_readonly_opt_in'):raise ValueError('unsupported access contract')
        shared=access_mode=='shared_readonly_opt_in'
        active, system, topology_problems = self.topology()
        records = []
        for node in sorted(self.sys_class.iterdir()):
            if (node/'partition').exists():
                continue  # whole devices displayed; partitions still participate in topology
            name = node.name; canonical = str(node.resolve())
            dev = text(node/'dev'); props = {}
            for line in text(self.udev/f'b{dev}').splitlines():
                if line.startswith('E:') and '=' in line:
                    k,v=line[2:].split('=',1);props[k]=v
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
                if controller is not None and controller.is_symlink():
                    resolved=controller.resolve()
                    namespaces=[p for p in resolved.iterdir() if re.fullmatch(r'nvme[0-9]+n[0-9]+',p.name)]
                    nvme_direct=(resolved in node.resolve().parents and text(resolved/'transport')=='pcie' and len(namespaces)==1)
                if not nvme_direct:reasons.append('single-namespace local PCIe NVMe controller mapping not proven')
            if not (direct or shared and nvme_direct and not virtual and not usb): reasons.append('independent physical ATA/SAS end-device path not proven')
            holder_proofs=[]
            try:
                related = [node]+[c for c in self.sys_class.iterdir() if (c/'partition').exists() and c.resolve().parent==node.resolve()]
                if shared and not virtual and not usb:
                    try:holder_proofs=self.shared_holders(node)
                    except (OSError,ValueError) as error:reasons.append('storage ownership unqualified: '+str(error))
                elif any(list((c/'holders').iterdir()) or ((c/'slaves').is_dir() and list((c/'slaves').iterdir())) for c in related):
                    reasons.append('active or aggregated storage ownership')
                if (node/'device/raid_level').exists() or (node/'device/raid_component').exists():
                    reasons.append('controller RAID member/volume backend is not approved')
                signatures = [props.get('ID_FS_TYPE','')]
                for child in related[1:]:
                    signatures.append(text(self.udev/f'b{text(child/"dev")}'))
                if any(any(mark in s for mark in ('zfs_member','linux_raid_member','LVM2_member','bcache','mpath')) for s in signatures):
                    reasons.append('storage-stack member signature; raw access not approved')
                size = int(text(node/'size'))*512
                logical = int(text(node/'queue/logical_block_size'))
                major,minor = map(int,dev.split(':'))
                if size<=0 or logical<=0: raise ValueError('invalid geometry')
            except (OSError, ValueError):
                reasons.append('incomplete device geometry/topology');size=0;logical=0;major=minor=-1
            if drive_class not in ('hdd','ssd','nvme'):reasons.append('media class unavailable')
            if shared and name in getattr(self,'complex_mount_members',set()):reasons.append('multi-device filesystem needs separate physical-member qualification')
            approval=getattr(self,'system_approval',None)
            authorized=(shared and approval is not None and stable in approval['device_ids'])
            if name in system and not authorized or name in active and not shared: reasons.append('mounted/system/swap device is active')
            if authorized and name in self.swap_members and not approval['swap']:
                reasons.append('disk-backed swap requires separate explicit qualification/authorization')
            path = self.dev_root/name
            if not os.access(path,os.R_OK): reasons.append('read permission unavailable; no automatic permission changes')
            identity = dict(device_id=stable or f'unresolved:{dev}:{name}', name=name, path=str(path),
                            sysfs=canonical, major=major, minor=minor, size_bytes=size,
                            logical_sector=logical, serial=serial, wwn=wwn)
            if shared:
                try:
                    endpoint=os.lstat(path);identity.update(node_device=endpoint.st_dev,node_inode=endpoint.st_ino)
                except OSError:reasons.append('shared canonical device endpoint unavailable')
            proof=dict(approval,topology_generation=self.topology_generation,physical_id=identity['device_id']) if authorized and name in system else {}
            records.append(dict(access_mode=access_mode,system_authorization=proof,mounted_or_active=True if name in active else False if self.topology_complete else None,device_id=identity['device_id'], identity=identity, model=entry['Model'],
                                transport=transport, drive_class=drive_class, internal=removable=='0' and not usb and not virtual,
                                excluded_automatic=usb or virtual, system_drive=True if name in system else False if self.topology_complete else None, topology_complete=self.topology_complete, classification_status='confirmed' if self.topology_complete else 'incomplete', holder_proofs=holder_proofs,
                                mount_namespace_unverified_only=topology_problems == [MOUNT_NAMESPACE_UNVERIFIED],
                                eligible=not reasons, reasons=reasons, sensors=self.sensors(node)))
        duplicates = Counter(r['device_id'] for r in records)
        for row in records:
            if duplicates[row['device_id']]>1:
                row['eligible']=False;row['reasons'].append('duplicate/ambiguous physical identity')
        return records

    def revalidate(self, expected: dict) -> dict:
        mode=expected.get('access_mode','exclusive')
        rows=self.discover(access_mode=mode) if mode!='exclusive' else self.discover()
        matches = [r for r in rows if r['device_id']==expected['device_id']]
        if len(matches)!=1 or not matches[0]['eligible'] or matches[0]['identity'] != expected['identity'] or matches[0].get('holder_proofs',[])!=expected.get('holder_proofs',[]) or matches[0].get('system_authorization',{})!=expected.get('system_authorization',{}):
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
        return read_storage_temperature_path(Path(path)) if path else None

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

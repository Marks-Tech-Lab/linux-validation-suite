"""Kernel and OpenZFS ownership proofs for shared physical reads."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import selectors
import stat
import subprocess
import time

from .lvs_storage_thermal_system import owned_path

_ZPOOL = (Path('/usr/local/bin/zpool'), Path('/usr/sbin/zpool'), Path('/usr/bin/zpool'))
_BLKID = (Path('/usr/sbin/blkid'), Path('/usr/bin/blkid'))
_MD_REDUNDANT = {'raid1', 'raid4', 'raid5', 'raid6', 'raid10'}
_ZFS_GROUPS = {'root', 'mirror', 'raidz', 'draid', 'replacing', 'spare'}
_ZFS_CLASSES = ('vdevs', 'dedup', 'special', 'logs', 'l2cache', 'spares')


def md_status(node: Path, slaves: dict[str, Path]) -> dict:
    md = node / 'md'
    def read(key):
        return (md/key).read_text().strip()
    level, state, version = (read(key) for key in ('level', 'array_state', 'metadata_version'))
    if level not in _MD_REDUNDANT | {'raid0', 'linear'} or version not in {'0.90', '1.0', '1.1', '1.2'}:
        raise ValueError('unsupported Linux md level or metadata format')
    if state not in {'active', 'active-idle', 'clean', 'readonly', 'read-auto', 'write-pending'}:
        raise ValueError('Linux md is inactive or its array state is unqualified')
    if level in _MD_REDUNDANT and (read('sync_action') != 'idle' or read('degraded') != '0'):
        raise ValueError('Linux md is synchronizing, recovering or degraded')
    if int(read('raid_disks')) != len(slaves) or not slaves:
        raise ValueError('Linux md membership is incomplete or contains spares')
    members=[]
    for name, path in sorted(slaves.items()):
        component=md/f'dev-{name}'
        if (component/'block').resolve(strict=True)!=path:
            raise ValueError('Linux md component identity differs from kernel dependencies')
        member_state=set((component/'state').read_text().strip().split(','))
        slot=int((component/'slot').read_text())
        if member_state-{'in_sync', 'write_mostly', 'failfast'} or 'in_sync' not in member_state:
            raise ValueError('Linux md member is not in sync')
        members.append([name, (path/'dev').read_text().strip(), slot])
    if {m[2] for m in members} != set(range(len(slaves))):
        raise ValueError('Linux md component roles are incomplete or ambiguous')
    proof=dict(level=level, metadata=version, members=members,
               device=(node/'dev').read_text().strip(), sectors=int((node/'size').read_text()))
    if proof['sectors'] <= 0:
        raise ValueError('Linux md geometry unavailable')
    return proof


def _trusted_command(candidates):
    for path in candidates:
        try:
            if path.is_symlink() and path.lstat().st_uid!=0:
                raise ValueError('untrusted storage utility symlink')
            executable=owned_path(path.resolve(strict=True))
        except FileNotFoundError:
            continue
        if os.access(executable,os.X_OK):
            return executable
    raise ValueError('trusted storage utility is unavailable')


def _inventory_command(candidates, args, limit, timeout=3, empty_status=None):
    executable=_trusted_command(candidates)
    deadline=time.monotonic()+timeout
    with subprocess.Popen([str(executable),*args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, cwd='/',
                          env={'LC_ALL':'C','PATH':'/usr/sbin:/usr/bin'}) as child:
        output=bytearray()
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(child.stdout,selectors.EVENT_READ)
                while selector.select(max(0, deadline-time.monotonic())):
                    chunk=os.read(child.stdout.fileno(),min(65536,limit+1-len(output)))
                    if not chunk:
                        break
                    output.extend(chunk)
                    if len(output)>limit:
                        raise ValueError('storage inventory exceeds output bound')
                else:
                    raise ValueError('storage inventory command timed out')
            status=child.wait(timeout=max(0,deadline-time.monotonic()))
            if status!=0 and (status!=empty_status or output):
                raise ValueError('storage inventory command failed')
        except subprocess.TimeoutExpired as error:
            raise ValueError('storage inventory command timed out') from error
        finally:
            if child.poll() is None:
                child.kill()
    return bytes(output)


def _guid(value):
    if type(value) is int and 0<value<2**64:
        return str(value)
    if type(value) is str and re.fullmatch(r'[1-9][0-9]{0,19}',value) and int(value)<2**64:
        return value
    raise ValueError('invalid ZFS GUID')


def _unique_object(pairs):
    result={}
    for key,value in pairs:
        if key in result:
            raise ValueError('ambiguous duplicate storage inventory field')
        result[key]=value
    return result


def _vdevs(tree, depth=0):
    if depth>16 or not isinstance(tree,dict) or not tree:
        raise ValueError('invalid ZFS vdev tree')
    for vdev in tree.values():
        if not isinstance(vdev,dict):
            raise ValueError('invalid ZFS vdev record')
        kind=vdev.get('vdev_type')
        children=vdev.get('vdevs')
        if children is not None and kind in _ZFS_GROUPS and not vdev.get('path'):
            yield from _vdevs(children,depth+1)
        elif children is None and kind=='disk' and not vdev.get('not_present'):
            yield vdev
        else:
            raise ValueError('ZFS vdev physical membership unresolved')


def block_signature(path: Path) -> dict:
    raw = _inventory_command(_BLKID, ['-p','-o','export','--',str(path)], 32*1024, empty_status=2)
    return _unique_object(line.split('=',1) for line in raw.decode('utf-8').splitlines() if '=' in line)


def inactive_member_identity(label):
    """Stable PV or pool/vdev identity, without interpreting names or metadata."""
    kind = label.get('TYPE')
    uuid = label.get('UUID', '')
    if kind == 'LVM2_member' and re.fullmatch(r'[A-Za-z0-9]{6}(?:-[A-Za-z0-9]{4}){5}-[A-Za-z0-9]{6}', uuid):
        return dict(kind='lvm', uuid=uuid)
    if kind == 'zfs_member':
        return dict(kind='zfs', uuid=_guid(uuid), vdev_guid=_guid(label.get('UUID_SUB')))
    raise ValueError('inactive storage member label identity unavailable')


def _zfs_label_matches(path: str, label: dict, pool_guid: str, vdev_guid: str) -> bool:
    fields=('UUID','UUID_SUB')
    if label.get('TYPE')=='zfs_member' and tuple(label.get(field) for field in fields)==(pool_guid,vdev_guid):
        return True
    current=block_signature(Path(path))
    return current.get('TYPE')=='zfs_member' and tuple(current.get(field) for field in fields)==(pool_guid,vdev_guid)


def zfs_pools(pool_names, block_identity, labels):
    """Bind each imported path to its current block identity and ZFS label GUIDs."""
    raw=_inventory_command(_ZPOOL,['status','-j','-p','-P'],2*1024*1024)
    inventory=json.loads(raw,object_pairs_hook=_unique_object)
    if not isinstance(inventory,dict) or not isinstance(inventory.get('pools'),dict):
        raise ValueError('missing structured ZFS pool inventory')
    schema=inventory.get('output_version')
    if not isinstance(schema,dict) or schema.get('vers_major')!=0 or schema.get('vers_minor')!=1:
        raise ValueError('unsupported ZFS status JSON schema')
    if set(inventory['pools'])!=pool_names:
        raise ValueError('ZFS imported pool membership changed or is incomplete')
    result={}
    for name,pool in inventory['pools'].items():
        if not isinstance(pool,dict) or pool.get('name')!=name or 'vdevs' not in pool:
            raise ValueError('invalid imported ZFS pool identity')
        pool_guid=_guid(pool.get('pool_guid'))
        qualified=pool.get('state')=='ONLINE' and pool.get('error_count') in (0,'0')
        for key in ('scan_stats','removal_stats','raidz_expand_stats'):
            if key in pool:
                operation=pool[key]
                if not isinstance(operation,dict) or operation.get('state') not in {'NONE','FINISHED','CANCELED'}:
                    qualified=False
                if isinstance(operation,dict) and operation.get('err_scrub_state','NONE') not in {'NONE','FINISHED','CANCELED'}:
                    qualified=False
        members={}
        for key in _ZFS_CLASSES:
            if key not in pool:
                continue
            for vdev in _vdevs(pool[key]):
                raw_path=vdev.get('path')
                if not isinstance(raw_path,str):
                    raise ValueError('missing ZFS block member path')
                path=Path(raw_path)
                if not path.is_relative_to('/dev') or '..' in path.parts:
                    raise ValueError('ZFS member is not a local block endpoint')
                endpoint,device,leaves=block_identity(path)
                guid=_guid(vdev.get('guid'))
                if not _zfs_label_matches(str(path),labels(device),pool_guid,guid):
                    raise ValueError('ZFS vdev label does not match imported membership')
                if block_identity(path)!=(endpoint,device,leaves):
                    raise ValueError('ZFS vdev block identity changed during discovery')
                if vdev.get('state')!='ONLINE' or any(vdev.get(error) not in (0,'0')
                                                     for error in ('read_errors','write_errors','checksum_errors')):
                    qualified=False
                record=dict(endpoint=endpoint,device=device,guid=guid,leaves=sorted(leaves))
                if guid in members and members[guid]!=record:
                    raise ValueError('ZFS vdev GUID resolves to multiple block endpoints')
                members[guid]=record
        if not members or len({m['device'] for m in members.values()})!=len(members):
            raise ValueError('ambiguous or incomplete ZFS physical membership')
        result[name]=dict(kind='zfs',pool=name,guid=pool_guid,
                          members=[members[guid] for guid in sorted(members)],qualified=qualified)
    return result

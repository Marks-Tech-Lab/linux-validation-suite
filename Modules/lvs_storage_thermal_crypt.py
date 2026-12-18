"""Key-free kernel status proof for conventional dm-crypt and linear LVM.

Never request DM_STATUS_TABLE_FLAG: table parameters can contain encryption keys.
Only fixed INFO/NOFLUSH and dependency-number ioctls are permitted;
raw response buffers are not evidence.
"""
from __future__ import annotations
import fcntl
import os
from pathlib import Path
import re
import stat
import struct


def crypt_status(node: Path, control=Path('/dev/mapper/control')) -> dict:
    return _mapping_status(node, control, b'crypt', r'CRYPT-LUKS[12]-[0-9a-fA-F]{32}-.+')


def lvm_status(node: Path, control=Path('/dev/mapper/control')) -> dict:
    return _mapping_status(node, control, b'linear', r'LVM-[A-Za-z0-9]{64}')


def lvm_dependencies(node: Path, control=Path('/dev/mapper/control')) -> dict:
    """Return the stable active-table device numbers, without table parameters."""
    major, minor = map(int, (node/'dev').read_text().strip().split(':'))
    uuid = (node/'dm/uuid').read_text().strip()
    if not re.fullmatch(r'LVM-[A-Za-z0-9]{64}', uuid):
        raise ValueError('detached device-mapper dependency is not a recognized LVM mapping')
    fd = os.open(control, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW)
    try:
        if not stat.S_ISCHR(os.fstat(fd).st_mode):
            raise ValueError('device-mapper control is not a character device')
        snapshots = []
        for _ in range(2):
            data = bytearray(256 * 1024)
            struct.pack_into('=3I', data, 0, 4, 0, 0)
            struct.pack_into('=II', data, 12, len(data), 312)
            struct.pack_into('=Q', data, 40, os.makedev(major, minor))
            fcntl.ioctl(fd, 0xC138FD0B, data, True)  # DM_TABLE_DEPS, no target table or key data
            size, start, targets = struct.unpack_from('=III', data, 12)
            flags, event = struct.unpack_from('=II', data, 28)
            device = struct.unpack_from('=Q', data, 40)[0]
            actual_uuid = bytes(data[176:305]).split(b'\0', 1)[0].decode('ascii')
            if (size > len(data) or start < 312 or start % 8 or start + 8 > size or not targets
                    or device != os.makedev(major, minor) or actual_uuid != uuid
                    or flags & ((1 << 1) | (1 << 6) | (1 << 8) | (1 << 17) | (1 << 18))
                    or not flags & (1 << 5)):
                raise ValueError('ambiguous, suspended or changing LVM dependency table')
            count = struct.unpack_from('=I', data, start)[0]
            if not count or start + 8 + count * 8 != size:
                raise ValueError('incomplete LVM dependency inventory')
            numbers = struct.unpack_from(f'={count}Q', data, start + 8)
            if len(set(numbers)) != count or any(
                    number > 0xffffffff or not os.major(number)
                    or os.makedev(os.major(number), os.minor(number)) != number
                    for number in numbers):
                raise ValueError('ambiguous LVM dependency device numbers')
            snapshots.append(dict(device=f'{major}:{minor}', uuid=uuid, event=event,
                                  dependencies=sorted(f'{os.major(n)}:{os.minor(n)}' for n in numbers)))
        if snapshots[0] != snapshots[1]:
            raise ValueError('LVM dependency generation changed')
        return snapshots[0]
    finally:
        os.close(fd)


def _mapping_status(node: Path, control: Path, target: bytes, uuid_pattern: str) -> dict:
    """Query active target type, generation and geometry without table parameters."""
    major,minor=map(int,(node/'dev').read_text().strip().split(':'))
    uuid=(node/'dm/uuid').read_text().strip()
    if not re.fullmatch(uuid_pattern,uuid):
        raise ValueError('unsupported device-mapper UUID or mapping class')
    fd=os.open(control,os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW)
    try:
        s=os.fstat(fd)
        if not stat.S_ISCHR(s.st_mode):raise ValueError('device-mapper control is not a character device')
        result=[]
        for _ in range(2):
            data=bytearray(4096 if target==b'crypt' else 256*1024)
            struct.pack_into('=3I',data,0,4,0,0)
            struct.pack_into('=II',data,12,len(data),312)
            struct.pack_into('=I',data,28,1<<11)  # NOFLUSH, INFO (not TABLE)
            struct.pack_into('=Q',data,40,os.makedev(major,minor))
            fcntl.ioctl(fd,0xC138FD0C,data,True)  # DM_TABLE_STATUS, sizeof(dm_ioctl)=312
            size,start,count=struct.unpack_from('=III',data,12)
            flags,event=struct.unpack_from('=II',data,28)
            dev=struct.unpack_from('=Q',data,40)[0]
            actual_uuid=bytes(data[176:305]).split(b'\0',1)[0].decode('ascii')
            if (size>len(data) or start<312 or start+40>size or not 0<count<=(size-start)//40
                    or (target==b'crypt' and count!=1) or dev!=os.makedev(major,minor)
                    or actual_uuid!=uuid or flags&((1<<1)|(1<<6)|(1<<8)|(1<<4)) or not flags&(1<<5)):
                raise ValueError('ambiguous, suspended or changing device-mapper ownership')
            position=start
            geometry=[]
            sectors=0
            for index in range(count):
                if position+40>size:
                    raise ValueError('incomplete device-mapper target status')
                sector,length,status,next_offset,kind=struct.unpack_from('=QQiI16s',data,position)
                if sector!=sectors or length<=0 or status or kind.split(b'\0',1)[0]!=target:
                    raise ValueError('unsupported device-mapper target type or geometry')
                if index<count-1 and (next_offset%8 or start+next_offset<position+40):
                    raise ValueError('invalid device-mapper target status offset')
                position=start+next_offset
                sectors+=length
                geometry.append(length)
            # INFO status carries no table parameters. Do not retain any payload.
            proof=dict(device=f'{major}:{minor}',uuid=uuid,event=event,sectors=sectors)
            if target==b'linear':proof['segments']=geometry
            result.append(proof)
        if result[0]!=result[1]:raise ValueError('device-mapper generation changed')
        if int((node/'size').read_text())!=result[0]['sectors']:raise ValueError('device-mapper geometry mismatch')
        return result[0]
    finally:os.close(fd)

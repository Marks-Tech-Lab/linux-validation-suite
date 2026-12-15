"""Exercise authoritative ownership with synthetic block and pool inventories."""
import json
import os
from pathlib import Path
import stat
import struct
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

from Modules.lvs_storage_thermal_stacks import zfs_pools
from Modules.lvs_storage_thermal_crypt import lvm_status
from smoke_tests.storage_thermal_foundation_checks import rejects
from smoke_tests.storage_thermal_runner_checks import TopologyFixture


def run_thermal_stack_checks():
    with tempfile.TemporaryDirectory() as directory:
        fixture = TopologyFixture(directory)
        disks = [fixture.disk(f'sd{letter}', serial=f'DRIVE-{letter}') for letter in 'abcde']
        array = fixture.root/'virtual/block/md127'
        for part in ('slaves', 'holders', 'md', 'queue'):
            (array/part).mkdir(parents=True)
        (fixture.sys/'md127').symlink_to(array)
        for key, value in {'dev': '9:127', 'size': '65536', 'md/level': 'raid10', 'md/array_state': 'clean',
                           'md/metadata_version': '1.2', 'md/raid_disks': '4', 'md/sync_action': 'idle',
                           'md/degraded': '0'}.items():
            (array/key).write_text(value)
        for slot, disk in enumerate(disks[:4]):
            (disk/'holders/md127').symlink_to(array)
            (array/'slaves'/disk.name).symlink_to(disk)
            member = array/'md'/f'dev-{disk.name}'
            member.mkdir()
            (member/'block').symlink_to(disk)
            (member/'state').write_text('in_sync')
            (member/'slot').write_text(str(slot))
            (fixture.udev/f'b8:{slot}').write_text(f'E:ID_FS_TYPE=linux_raid_member\nE:ID_WWN=0x500000000000000{slot}\n')
        (fixture.udev/'b8:4').write_text('E:ID_WWN=0x5000000000000004\n')
        root = '1 0 0:1 / / rw - rootfs rootfs rw\n'
        (fixture.proc/'self/mountinfo').write_text(root + '2 1 9:127 / /data rw - ext4 /dev/md127 rw\n')
        with patch('Modules.lvs_storage_thermal_targets.Path.exists', autospec=True,
                   side_effect=lambda path: str(path) not in ('/.dockerenv','/run/.containerenv') and os.path.exists(path)):
            def discover():
                return {r['identity']['name']: r for r in fixture.resolver.discover(access_mode='shared_readonly_opt_in')}
            rows = discover()
            assert all(rows[d.name]['eligible'] and rows[d.name]['holder_proofs'][0]['level'] == 'raid10' for d in disks[:4]), {n:r['reasons'] for n,r in rows.items()}
            assert rows['sde']['eligible'] and not rows['sde']['holder_proofs']
            (array/'md/sync_action').write_text('resync')
            rows = discover()
            assert all(not rows[d.name]['eligible'] for d in disks[:4]) and rows['sde']['eligible']
            (array/'md/sync_action').write_text('idle')
            (fixture.proc/'self/mountinfo').write_text('1 0 9:127 / / rw - ext4 /dev/md127 rw\n')
            assert all(discover()[d.name]['system_drive'] for d in disks[:4])
            (fixture.proc/'self/mountinfo').write_text(root)
            mapping = fixture.root/'virtual/block/dm-0'
            for part in ('slaves', 'holders', 'dm'):
                (mapping/part).mkdir(parents=True)
            (mapping/'dev').write_text('253:0')
            (mapping/'dm/uuid').write_text('LVM-' + 'a'*64)
            (mapping/'size').write_text('65536')
            (fixture.sys/'dm-0').symlink_to(mapping)
            (mapping/'slaves/md127').symlink_to(array)
            (array/'holders/dm-0').symlink_to(mapping)
            (fixture.udev/'b9:127').write_text('E:ID_FS_TYPE=LVM2_member\n')
            with patch('Modules.lvs_storage_thermal_targets.lvm_status', return_value={'sectors': 65536, 'event': 1}):
                layered = discover()
                assert all(layered[d.name]['eligible'] and {p['kind'] for p in layered[d.name]['holder_proofs']} == {'lvm', 'md'}
                           for d in disks[:4])
            (array/'holders/dm-0').unlink()
            assert not discover()['sda']['eligible'] and discover()['sde']['eligible']
        target_type = [b'linear']
        def dm_status(_fd, _request, buffer, _mutate):
            assert struct.unpack_from('=I', buffer, 28)[0] == 1 << 11  # INFO and NOFLUSH
            struct.pack_into('=III', buffer, 12, 392, 312, 2)
            struct.pack_into('=II', buffer, 28, 1 << 5, 13)
            buffer[176:244] = ('LVM-' + 'a'*64).encode()
            struct.pack_into('=QQiI16s', buffer, 312, 0, 16384, 0, 40, target_type[0])
            struct.pack_into('=QQiI16s', buffer, 352, 16384, 49152, 0, 0, target_type[0])
        control = fixture.root/'control'
        control.touch()
        with patch('Modules.lvs_storage_thermal_crypt.os.fstat', return_value=SimpleNamespace(st_mode=stat.S_IFCHR)), \
             patch('Modules.lvs_storage_thermal_crypt.fcntl.ioctl', side_effect=dm_status):
            assert lvm_status(mapping, control)['segments'] == [16384, 49152]
            target_type[0] = b'thin'
            rejects(lambda: lvm_status(mapping, control))

    leaf = dict(vdev_type='disk', guid='456', path='/dev/disk/by-id/pool', state='ONLINE',
                read_errors='0', write_errors='0', checksum_errors='0')
    group = dict(vdev_type='root', vdevs={'disk': leaf})
    pool = dict(name='tank', state='ONLINE', pool_guid='123', error_count='0', vdevs={'tank': group})
    inventory = dict(output_version={'vers_major': 0, 'vers_minor': 1}, pools={'tank': pool})
    def ownership():
        return zfs_pools({'tank'}, lambda _: ('sdf2', '8:82', {'sdf'}),
                         lambda _: {'TYPE': 'zfs_member', 'UUID': '123', 'UUID_SUB': '456'})
    with patch('Modules.lvs_storage_thermal_stacks._inventory_command', side_effect=lambda *args, **kw: json.dumps(inventory).encode()):
        owner = ownership()['tank']
        assert owner['qualified'] and owner['members'] == [dict(endpoint='sdf2', device='8:82', guid='456', leaves=['sdf'])]
        pool['scan_stats'] = {'state': 'SCANNING'}
        assert not ownership()['tank']['qualified']
        leaf['guid'] = '457'
        rejects(ownership)
        inventory['pools'] = {}
        rejects(ownership)

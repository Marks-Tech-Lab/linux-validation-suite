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
from Modules.lvs_storage_thermal_crypt import lvm_dependencies, lvm_status
from Modules.lvs_storage_thermal import ThermalConfig
from Modules.lvs_storage_thermal_runner import ThermalRunner
from Modules.lvs_storage_thermal_targets import inactive_members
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
        # The detached dependency query reads only kernel block numbers, never
        # device-mapper table parameters (which may contain encryption keys).
        dependency = [os.makedev(8, 97)]
        flags = [1 << 5]
        def dependency_ioctl(_fd, request, buffer, _mutate):
            assert request == 0xC138FD0B and struct.unpack_from('=I', buffer, 28)[0] == 0
            struct.pack_into('=III', buffer, 12, 328, 312, 1)
            struct.pack_into('=II', buffer, 28, flags[0], 13)
            buffer[176:244] = ('LVM-' + 'a'*64).encode()
            struct.pack_into('=IIQ', buffer, 312, 1, 0, dependency[0])
        with patch('Modules.lvs_storage_thermal_crypt.os.fstat', return_value=SimpleNamespace(st_mode=stat.S_IFCHR)), \
             patch('Modules.lvs_storage_thermal_crypt.fcntl.ioctl', side_effect=dependency_ioctl):
            assert lvm_dependencies(mapping, control)['dependencies'] == ['8:97']
            for flag in (1 << 1, 1 << 6, 1 << 8, 1 << 17, 1 << 18):
                flags[0] = (1 << 5) | flag
                rejects(lambda: lvm_dependencies(mapping, control))
            flags[0] = 1 << 5
            dependency[0] = 0
            rejects(lambda: lvm_dependencies(mapping, control))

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

    run_inactive_member_checks()


def run_inactive_member_checks():
    """Mixed partitions, authoritative kernel ownership, and direct label checks."""
    with tempfile.TemporaryDirectory() as directory:
        f = TopologyFixture(directory)
        first = f.disk('sdh', serial='MIXED', rotating=0)
        second = f.disk('sdi', serial='ZFS-HDD')
        independent = f.disk('sdj', serial='INDEPENDENT')
        f.resolver.sys_module = f.root/'modules'
        f.resolver.sys_module.mkdir()
        (f.proc/'modules').write_text('')
        partitions = f.proc/'partitions'
        partitions.write_text('major minor  #blocks  name\n')
        direct_labels = {}
        member_stats = {}

        def partition(disk, number, minor, label):
            name = disk.name + str(number)
            node = disk/name
            node.mkdir()
            for d in ('holders', 'slaves'):
                (node/d).mkdir()
            for field, value in dict(partition=str(number), dev=f'8:{minor}', size='16384', start='2048').items():
                (node/field).write_text(value)
            (f.sys/name).symlink_to(node)
            (f.dev/name).touch()
            member_stats[f.dev/name] = SimpleNamespace(st_mode=stat.S_IFBLK, st_rdev=os.makedev(8, minor),
                                                       st_dev=1, st_ino=minor, st_uid=0)
            write_label(node, label)
            return node

        def write_label(node, label):
            (f.udev/('b'+(node/'dev').read_text())).write_text(
                ''.join(f'E:ID_FS_{k}={v}\n' for k, v in label.items()))
            direct_labels[node.name] = label.copy()

        pv = dict(TYPE='LVM2_member', UUID='abc123-abcd-1234-abcd-1234-abcd-abc123')
        zfs1 = dict(TYPE='zfs_member', UUID='123', UUID_SUB='456')
        zfs2 = dict(TYPE='zfs_member', UUID='123', UUID_SUB='789')
        p1 = partition(first, 1, 81, pv)
        p2 = partition(first, 2, 82, zfs1)
        p3 = partition(second, 1, 97, zfs2)
        original_lstat = Path.lstat
        original_stat = Path.stat

        def discover(mode='shared_readonly_opt_in'):
            return {r['identity']['name']: r for r in f.resolver.discover(access_mode=mode)}

        with patch('Modules.lvs_storage_thermal_targets.os.geteuid', return_value=0), \
             patch('Modules.lvs_storage_thermal_targets.Path.exists', autospec=True,
                   side_effect=lambda p: str(p) not in ('/.dockerenv','/run/.containerenv') and os.path.exists(p)), \
             patch('Modules.lvs_storage_thermal_targets.Path.lstat', autospec=True,
                   side_effect=lambda p: member_stats[p] if p in member_stats else original_lstat(p)), \
             patch('Modules.lvs_storage_thermal_targets.block_signature',
                   side_effect=lambda p: direct_labels.get(p.name, {})) as probe, \
             patch('Modules.lvs_storage_thermal_btrfs.probe_endpoint'):
            rows = discover()
            assert all(rows[name]['eligible'] for name in ('sdh', 'sdi', 'sdj')), rows
            assert [(r['endpoint'], r['kind']) for r in inactive_members(rows['sdh']['storage_ownership'])] == [
                ('sdh1', 'lvm'), ('sdh2', 'zfs')]
            assert len(inactive_members(rows['sdi']['storage_ownership'])) == 1
            probe.assert_not_called()  # periodic kernel discovery does not re-read every raw label
            assert not discover('exclusive')['sdh']['eligible']
            f.resolver.check_btrfs(rows['sdh'])
            assert {'sdh1', 'sdh2'} <= {call.args[0].name for call in probe.call_args_list}
            f.resolver.revalidate(rows['sdh'])

            runner = ThermalRunner('/bin/true', '/bin/true', targets=f.resolver,
                                   source=lambda: {}, budget=lambda: dict(memory_budget=2**30, fd_limit=256),
                                   temperature_reader=lambda row: dict(value_c=30, complete=True))
            config = ThermalConfig(access_mode='shared_readonly_opt_in', aggregate_iops_limit=10000,
                                   aggregate_bps_limit=2**30)
            plan = runner.plan(config, list(rows.values()), {'status': 'available'})
            assert set(plan['runnable_devices']) == {r['device_id'] for r in rows.values()}
            from Modules.lvs_storage_thermal_results import normalize, not_run
            from Modules.lvs_storage_thermal_reporting import activity_projection, activity_text
            result = normalize(not_run('Cancelled before admission', readiness=plan))
            report = activity_projection(result)
            mixed = next(d for d in report['drives'] if d['physical_drive_id'] == rows['sdh']['device_id'])
            assert mixed['assigned_iops'] is None and len(mixed['inactive_members']) == 2
            assert 'Verified locally inactive at readiness (sdh1 LVM, sdh2 ZFS)' in '\n'.join(activity_text(report))
            from Modules.lvs_storage_thermal_runner import approve_unmonitored
            from dataclasses import replace
            unmonitored = approve_unmonitored(replace(config, monitoring='approved_unmonitored',
                                                      unmonitored_approval='pending'), [], 'fixture')
            plan = runner.plan(unmonitored, list(rows.values()), {'status': 'available'})
            assert plan['runnable_devices'] == [rows['sdj']['device_id']]
            runner.temperature = lambda row: dict(value_c=None, complete=False, status='unavailable')
            plan = runner.plan(config, list(rows.values()), {'status': 'available'})
            assert rows['sdh']['device_id'] not in plan['unmonitored_candidates']
            assert rows['sdi']['device_id'] not in plan['unmonitored_candidates']

            direct_labels['sdh1'] = {**pv, 'UUID': 'def123-abcd-1234-abcd-1234-abcd-abc123'}
            rejects(lambda: f.resolver.check_btrfs(rows['sdh']))
            rejects(lambda: f.resolver.open(rows['sdh']))
            direct_labels['sdh1'] = pv.copy()
            (p1/'size').write_text('8192')
            rejects(lambda: f.resolver.revalidate(rows['sdh']))
            (p1/'size').write_text('16384')
            with patch('Modules.lvs_storage_thermal_targets.block_signature', side_effect=ValueError('ambivalent signature')):
                rejects(lambda: f.resolver.check_btrfs(rows['sdh']))

            write_label(p3, {**zfs2, 'UUID_SUB': '456'})
            assert not discover()['sdh']['eligible'] and not discover()['sdi']['eligible']
            write_label(p3, zfs2)
            write_label(p1, {'TYPE': 'LVM2_member'})
            assert not discover()['sdh']['eligible'] and discover()['sdj']['eligible']
            write_label(p1, pv)

            # A matching imported GUID also blocks a label whose endpoint is
            # absent from the imported tree. Missing/imported state is never
            # interpreted as a clean export.
            kstat = f.proc/'spl/kstat/zfs/tank'
            kstat.mkdir(parents=True)
            pool = dict(kind='zfs', pool='tank', guid='123', qualified=True,
                        members=[dict(endpoint='sdj', device=(independent/'dev').read_text(),
                                      guid='999', leaves=['sdj'])])
            with patch.object(f.resolver, 'imported_zfs', return_value={'tank': pool}):
                assert not discover()['sdh']['eligible'] and not discover()['sdi']['eligible']
            kstat.rmdir()
            (f.proc/'spl/kstat/zfs').rmdir()
            (f.proc/'modules').write_text('zfs 100 0 - Live 0\n')
            assert not discover()['sdh']['eligible'] and discover()['sdj']['eligible']
            (f.proc/'modules').write_text('')

            # Forward kernel dependencies can expose an owner even with a
            # missing reverse link. A fully qualified active LVM mapping also
            # cannot turn the other partition into an inactive-member claim.
            dm = f.root/'virtual/block/dm-0'
            for sub in ('slaves', 'holders', 'dm'):
                (dm/sub).mkdir(parents=True)
            (dm/'dev').write_text('253:0'); (dm/'size').write_text('16384')
            (dm/'dm/uuid').write_text('LVM-'+'a'*64)
            (f.sys/'dm-0').symlink_to(dm)
            (dm/'slaves'/p1.name).symlink_to(p1)
            partitions.write_text('253 0 8192 dm-0\n')
            assert not discover()['sdh']['eligible']
            rejects(lambda: f.resolver.revalidate(rows['sdh']))
            (p1/'holders/dm-0').symlink_to(dm)
            with patch('Modules.lvs_storage_thermal_targets.lvm_status', return_value={'sectors': 16384}):
                assert not discover()['sdh']['eligible'] and discover()['sdi']['eligible']
            (p1/'holders/dm-0').unlink()
            (dm/'slaves'/p1.name).unlink()
            # Actual SE-CC-0004 layout: a disconnected LVM mapping retains a
            # single dangling dependency, while two independent disks retain
            # inactive LVM/ZFS labels.
            missing = dm/'slaves/sdg1'
            missing.symlink_to(f.root/'pci/removed/block/sdg/sdg1')
            f.resolver.sys_dev_block = f.root/'sys-dev-block'
            f.resolver.sys_dev_block.mkdir()
            orphan = dict(device='253:0', uuid='LVM-'+'a'*64, event=13, dependencies=['8:65'])
            with patch('Modules.lvs_storage_thermal_targets.lvm_dependencies', return_value=orphan):
                isolated = discover()
                assert all(isolated[name]['eligible'] for name in ('sdh','sdi','sdj')), isolated
                proof = inactive_members(isolated['sdh']['storage_ownership'])[0]
                assert proof['detached_mapper_dependencies'][0]['missing_links'][0]['endpoint'] == 'sdg1'
                assert proof['detached_mapper_dependencies'][0]['dependencies'] == ['8:65']
                assert not isolated['dm-0']['eligible']
                f.resolver.revalidate(isolated['sdh'])
                # A missing link never overrides present device-number evidence.
                orphan['dependencies'] = ['8:97']
                assert not discover()['sdi']['eligible']
                rejects(lambda: f.resolver.revalidate(isolated['sdh']))
                orphan['dependencies'] = ['8:65']
                (f.resolver.sys_dev_block/'8:65').symlink_to(p1)
                assert not discover()['sdh']['eligible']
                (f.resolver.sys_dev_block/'8:65').unlink()
                partitions.write_text('253 0 8192 dm-0\n8 65 8192 sdg1\n')
                assert not discover()['sdi']['eligible']
                partitions.write_text('253 0 8192 dm-0\n')
                (f.sys/'sdg1').symlink_to(p1)
                assert not discover()['sdh']['eligible']
                (f.sys/'sdg1').unlink()
                # A mounted or held orphan still lacks globally safe ancestry.
                (f.proc/'self/mountinfo').write_text('1 0 253:0 / / rw - ext4 /dev/dm-0 rw\n')
                assert not discover()['sdh']['eligible']
                (f.proc/'self/mountinfo').write_text('1 0 0:1 / / rw - rootfs rootfs rw\n')
                (dm/'holders/unknown').symlink_to(p1)
                assert not discover()['sdh']['eligible']
                (dm/'holders/unknown').unlink()
                (dm/'slaves'/p1.name).symlink_to(p1)
                (p1/'holders/dm-0').symlink_to(dm)
                assert not discover()['sdi']['eligible']  # partly detached mapping
                (dm/'slaves'/p1.name).unlink()
                (p1/'holders/dm-0').unlink()
            with patch('Modules.lvs_storage_thermal_targets.lvm_dependencies', side_effect=OSError('dependency query failed')):
                assert not discover()['sdh']['eligible']
            with patch('Modules.lvs_storage_thermal_targets.lvm_dependencies',
                       side_effect=[orphan, dict(orphan, event=14)]):
                assert not discover()['sdh']['eligible']
            missing.unlink()
            (f.sys/'dm-0').unlink()
            assert not discover()['sdi']['eligible']  # mismatching kernel inventory
            partitions.write_text('')

            (f.proc/'self/mountinfo').write_text('1 0 8:97 / / rw - ext4 /dev/sdi1 rw\n')
            assert discover()['sdi']['system_drive'] and not discover()['sdi']['eligible']
            (f.proc/'self/mountinfo').write_text('1 0 0:1 / / rw - rootfs rootfs rw\n')
            (f.proc/'swaps').write_text(f'Filename Type Size Used Priority\n{f.dev/p3.name} partition 8192 0 -2\n')
            with patch('Modules.lvs_storage_thermal_targets.Path.stat', autospec=True,
                       side_effect=lambda p, **kw: member_stats[p] if p in member_stats else original_stat(p, **kw)):
                assert discover()['sdi']['system_drive'] and not discover()['sdi']['eligible']
            (f.proc/'swaps').write_text('Filename Type Size Used Priority\n')

            with patch('Modules.lvs_storage_thermal_targets.os.geteuid', return_value=1000):
                assert not discover()['sdh']['eligible']

            # A populated chassis still uses one shared kernel ownership
            # snapshot per discovery and no per-drive raw label probes here.
            for index in range(24):
                disk = f.disk(f'sd{chr(97 + index)}a', serial=f'ARRAY-{index}')
                partition(disk, 1, 120 + index, {**pv, 'UUID': f'{index:06d}-abcd-1234-abcd-1234-abcd-abc123'})
            probe.reset_mock()
            with patch.object(f.resolver, 'zfs_kernel_names', wraps=f.resolver.zfs_kernel_names) as inventory:
                large = discover()
                assert len([r for r in large.values() if r['eligible']]) == 27
                assert inventory.call_count <= 4
            probe.assert_not_called()

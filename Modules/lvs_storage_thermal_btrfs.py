"""Bounded read-only membership check for conventional Btrfs superblocks."""

import fcntl
import hashlib
import mmap
import os
import stat
import struct

SUPER_SIZE = 4096
SUPER_OFFSETS = (64 << 10, 64 << 20, 256 << 30)
MAGIC = b'_BHRfS_M'
TEMPORARY_MAGIC = b'!BHRfS_M'
SPECIAL_LAYOUT_FLAGS = 0x1F << 32  # seed, metadump and FSID-transition flags
ZONED_INCOMPAT = 1 << 12


def _crc32c(data):
    value = 0xFFFFFFFF
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = (value >> 1) ^ (0x82F63B78 if value & 1 else 0)
    return struct.pack('<I', value ^ 0xFFFFFFFF)


def _xxhash64(data):
    """Seed-zero XXH64 for the fixed superblock payload, a multiple of 32 bytes."""
    p1, p2, p3, p4 = (
        11400714785074694791, 14029467366897019727, 1609587929392839161,
        9650029242287828579,
    )
    mask = (1 << 64) - 1

    def rotate(value, bits):
        return ((value << bits) | (value >> (64 - bits))) & mask

    def round_word(accumulator, word):
        return (rotate((accumulator + word * p2) & mask, 31) * p1) & mask

    lanes = [(p1 + p2) & mask, p2, 0, (-p1) & mask]
    for words in struct.iter_unpack('<4Q', data):
        lanes = [round_word(lane, word) for lane, word in zip(lanes, words)]
    value = sum(rotate(lane, shift) for lane, shift in zip(lanes, (1, 7, 12, 18))) & mask
    for lane in lanes:
        value = ((value ^ round_word(0, lane)) * p1 + p4) & mask
    value = (value + len(data)) & mask
    value = ((value ^ (value >> 33)) * p2) & mask
    value = ((value ^ (value >> 29)) * p3) & mask
    return struct.pack('<Q', value ^ (value >> 32))


def _checksum(kind, data):
    if kind == 0:
        return _crc32c(data)
    if kind == 1:
        return _xxhash64(data)
    if kind == 2:
        return hashlib.sha256(data).digest()
    if kind == 3:
        return hashlib.blake2b(data, digest_size=32).digest()
    raise ValueError('unrecognized Btrfs superblock checksum type')


def verify_membership(read_super, offsets, *, expected_btrfs=False):
    """Reject incomplete/multi-device or conflicting metadata on one endpoint."""
    primary = None
    for offset in offsets:
        data = read_super(offset)
        if len(data) != SUPER_SIZE:
            raise ValueError('incomplete Btrfs superblock read')
        magic = data[0x40:0x48]
        if magic == TEMPORARY_MAGIC:
            raise ValueError('unfinished Btrfs filesystem initialization')
        if magic != MAGIC:
            continue
        bytenr, flags = struct.unpack_from('<QQ', data, 0x30)
        count, = struct.unpack_from('<Q', data, 0x88)
        incompat, = struct.unpack_from('<Q', data, 0xBC)
        kind, = struct.unpack_from('<H', data, 0xC4)
        fsid = data[0x20:0x30]
        checksum = _checksum(kind, data[0x20:])
        if bytenr != offset or not any(fsid) or data[:len(checksum)] != checksum or not count:
            raise ValueError('invalid Btrfs superblock membership evidence')
        if count > 1:
            raise ValueError('multi-device Btrfs member, including incomplete device sets, is unsupported')
        # Seed, image and changing-FSID states do not establish ordinary membership.
        if flags & SPECIAL_LAYOUT_FLAGS or incompat & ZONED_INCOMPAT:
            raise ValueError('Btrfs special-layout membership is unsupported')
        if offset == SUPER_OFFSETS[0]:
            primary = fsid
        elif fsid != primary:
            raise ValueError('Btrfs mirror membership conflicts with the primary superblock')
    if expected_btrfs and primary is None:
        raise ValueError('Btrfs signature lacks a verified primary superblock')


def probe_endpoint(path, device, size, *, expected_btrfs=False):
    """Validate the canonical block endpoint and read at most three aligned blocks."""
    before = path.lstat()
    if not stat.S_ISBLK(before.st_mode) or before.st_rdev != device:
        raise ValueError('Btrfs inspection endpoint identity changed')
    fd = os.open(path, os.O_RDONLY | os.O_DIRECT | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        opened = os.fstat(fd)
        if (not stat.S_ISBLK(opened.st_mode)
                or (opened.st_dev, opened.st_ino, opened.st_rdev) != (before.st_dev, before.st_ino, device)
                or struct.unpack('Q', fcntl.ioctl(fd, 0x80081272, bytes(8)))[0] != size):
            raise ValueError('Btrfs inspection endpoint identity or size changed')
        sector, = struct.unpack('I', fcntl.ioctl(fd, 0x1268, bytes(4)))
        if not sector or sector & (sector - 1) or SUPER_OFFSETS[0] % sector:
            raise ValueError('Btrfs superblock layout cannot be read with the device alignment')
        read_size = max(sector, SUPER_SIZE)
        offsets = [offset for offset in SUPER_OFFSETS if offset + read_size <= size]
        with mmap.mmap(-1, read_size) as buffer:
            def read_super(offset):
                if os.preadv(fd, [buffer], offset) != read_size:
                    raise ValueError('short read during Btrfs membership inspection')
                return buffer[:SUPER_SIZE]
            verify_membership(read_super, offsets, expected_btrfs=expected_btrfs)
        after = path.lstat()
        if (after.st_dev, after.st_ino, after.st_rdev) != (before.st_dev, before.st_ino, device):
            raise ValueError('Btrfs inspection endpoint was replaced')
    finally:
        os.close(fd)

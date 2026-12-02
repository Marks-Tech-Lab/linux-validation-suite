"""Build the pinned upstream fio privately when system fio is unqualified."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import tarfile
from tempfile import TemporaryDirectory


VERSION = 'fio-3.42'
ARCHIVE = 'third_party/fio/' + VERSION + '.tar.gz'
ARCHIVE_SHA256 = '9128d0c81bd7bffab0dd06cbfb755a05ef92f3b8a0b0c61f1b3538df6750f1e0'
CONFIGURE_FLAGS = (
    '--disable-native', '--disable-numa', '--disable-xnvme', '--disable-rados',
    '--disable-rbd', '--disable-http', '--disable-gfapi', '--disable-pmem',
    '--disable-lex', '--disable-tcmalloc',
)


def approved_source(root):
    """Read the exact approved archive. A local cache cannot establish trust."""
    archive = root / ARCHIVE
    if archive.is_symlink():
        raise ValueError('Unexpected bundled fio source link')
    with archive.open('rb') as stream:
        data = stream.read(9 * 1024 * 1024)
    if sha256(data).hexdigest() != ARCHIVE_SHA256:
        raise ValueError('Bundled fio source does not match the approved release')
    return data


def unpack(data, destination):
    total = 0
    with tarfile.open(fileobj=BytesIO(data), mode='r:gz') as archive:
        for entry in archive:
            parts = PurePosixPath(entry.name).parts
            if not parts or parts[0] != VERSION or '..' in parts or not (entry.isfile() or entry.isdir()):
                raise ValueError('Unexpected bundled fio archive entry')
            target = destination.joinpath(*parts)
            if entry.isdir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                total += entry.size
                if total > 24 * 1024 * 1024:
                    raise ValueError('Bundled fio archive exceeds its extraction limit')
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(entry) as source, target.open('xb') as output:
                    shutil.copyfileobj(source, output)
                target.chmod(0o700 if entry.mode & 0o111 else 0o600)


def build(root, workspace, compiler, make, env):
    """Compile one native fio executable, with no make install or device I/O."""
    with TemporaryDirectory(prefix='fio-build-', dir=workspace) as directory:
        build_dir = Path(directory)
        unpack(approved_source(root), build_dir)
        source = build_dir / VERSION
        commands = (['./configure', '--cc=' + compiler, *CONFIGURE_FLAGS], [make, '-j1', 'fio'])
        for command in commands:
            subprocess.run(command, cwd=source, env=env, check=True, capture_output=True,
                           text=True, timeout=600)
        fio = workspace / 'fio'
        shutil.copyfile(source / 'fio', fio)
        fio.chmod(0o700)
        return fio

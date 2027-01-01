"""Identify the exact physical JSON revision."""
from functools import lru_cache
from pathlib import Path
import hashlib

@lru_cache(maxsize=32)
def _digest(path, device, inode, size, stamp, changed):
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def physical_revision(record):
    path = Path(record['path'])
    st = path.stat()
    if (st.st_size, st.st_mtime_ns) != (record['size'], record['stamp']):
        raise ValueError('Physical JSON changed during access')
    args = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    value = _digest(str(path), *args)
    after = path.stat()
    if args != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns):
        raise ValueError('Physical JSON changed during hashing')
    return value


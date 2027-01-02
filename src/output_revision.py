"""Identify the exact physical JSON revision."""
from functools import lru_cache
from pathlib import Path
import hashlib

## @brief Read the physical file bytes and cache their SHA-256 by complete stat identity.
# @details Include file identity and revision information so a stale layout cannot be mistaken for
#   current data.
# @param path File path or physical path record for the current operation.
# @param device File device identifier included in the cache identity.
# @param inode File inode included in a revision-sensitive cache identity.
# @param size Size value or number of elements supplied by the caller.
# @param stamp File modification timestamp used in revision checks.
# @param changed File change timestamp in nanoseconds.
# @return Hexadecimal SHA-256 of the file content.
@lru_cache(maxsize=32)
def _digest(path, device, inode, size, stamp, changed):
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


## @brief Verify the exact physical JSON file revision before and after computing its SHA-256.
# @details Include file identity and revision information so a stale layout cannot be mistaken for
#   current data.
# @param record Registered document, glyph or dependency record for this operation.
# @return Hexadecimal SHA-256 digest of the verified physical file.
def physical_revision(record):
    path = Path(record['path'])
    st = path.stat()
    if (st.st_size, st.st_mtime_ns) != (record['size'], record['stamp']):
        raise ValueError('Physical JSON changed during access')
    # File identity and change time prevent cache reuse when a different
    # physical file happens to have the same size and modification time.
    args = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    value = _digest(str(path), *args)
    # A concurrent rewrite invalidates the result even if the hash
    # calculation itself completed without an I/O exception.
    after = path.stat()
    if args != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns):
        raise ValueError('Physical JSON changed during hashing')
    return value


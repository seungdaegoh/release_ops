"""Cross-platform blocking file lock and atomic replace (standard library only).

`fcntl` exists only on macOS/Linux. On Windows the same lock is taken with `msvcrt.locking` on byte 0 of the lock
file. Both wait until the lock is free (up to LOCK_TIMEOUT seconds on Windows) and are released by `unlock` or when
the handle is closed or the process dies.

    with path.open("a") as handle:
        lock_exclusive(handle)
        ...
"""
import os
import time

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt

LOCK_TIMEOUT = 30.0


def lock_exclusive(handle, timeout=LOCK_TIMEOUT):
    if fcntl:
        fcntl.flock(handle, fcntl.LOCK_EX)
        return
    handle.seek(0)
    deadline = time.monotonic() + timeout
    while True:
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)  # byte 0; may lie past the end of an empty file
            return
        except OSError:
            if time.monotonic() >= deadline:
                raise TimeoutError("lock is still held after %g s: %s" % (timeout, getattr(handle, "name", handle)))
            time.sleep(0.05)


def unlock(handle):
    if fcntl:
        fcntl.flock(handle, fcntl.LOCK_UN)
    else:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def replace_atomic(src, dst, attempts=8, first_delay=0.05):
    """os.replace that survives a Windows sharing violation (antivirus, indexer or a reader holding the target)."""
    delay = first_delay
    for attempt in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(delay)
            delay *= 2

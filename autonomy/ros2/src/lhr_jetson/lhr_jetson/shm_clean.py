"""
Delete the files that killed nodes left in /dev/shm.

Fast DDS keeps its messages in files there. A node that ends deletes its files.
A killed node cannot, so they use memory until a reboot. Fast DDS locks one file
(``*_el``) for as long as the process runs, and the kernel drops the lock when the
process dies. So a file whose lock is free has no owner.

``fastdds shm clean`` uses the same locks, but it also makes lock files. While
other nodes start, it can then delete a file of a node that runs.
"""

import fcntl
import os
from pathlib import Path
import re
import sys
import time

SHM = Path('/dev/shm')
# The lock of a segment (the messages that a process sends) or of a port (its input).
LOCK = re.compile(r'(fastrtps_(?:[0-9a-f]{16}|port\d+))_el')
# Fast DDS makes the lock file a moment before it takes the lock. So a file counts as
# dead only when its lock is free two times, with this time between.
SETTLE_S = 0.1


def dead_locks(folder):
    """Yield the path and the open file of each lock that has no owner; hold it meanwhile."""
    for path in sorted(folder.iterdir()):
        if not LOCK.fullmatch(path.name):
            continue
        try:
            # Read only, because this must never make a lock file.
            with open(path) as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                yield path, lock
        except OSError:
            # It is locked, gone, or another user's.
            continue


def clean(folder=SHM):
    """Delete the files of dead processes; return how many bytes that gave back."""
    first = {path: os.fstat(lock.fileno()).st_ino for path, lock in dead_locks(folder)}
    if not first:
        return 0
    time.sleep(SETTLE_S)
    freed = 0
    for path, lock in dead_locks(folder):
        if first.get(path) != os.fstat(lock.fileno()).st_ino:
            continue
        name = LOCK.fullmatch(path.name)[1]
        # The lock file goes last. If the clean stops halfway, the next one goes on.
        for file in (folder / name, folder / f'sem.{name}_mutex', path):
            try:
                size = file.stat().st_blocks * 512
                file.unlink()
                freed += size
            except OSError:
                # It is gone, or another user's.
                continue
    return freed


def main(folder=SHM):
    """Clean, and never fail: a car that cannot clean must still start."""
    try:
        freed = clean(folder)
    except OSError as error:
        print(f'shm_clean: cannot clean {folder}: {error}', file=sys.stderr)
        return
    if freed:
        print(f'shm_clean: deleted {freed / 1e6:.0f} MB of killed nodes from {folder}')


# The gate and the fault matrix start this file from the source tree.
if __name__ == '__main__':
    main()

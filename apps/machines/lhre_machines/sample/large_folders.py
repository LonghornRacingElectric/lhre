"""Sizes of the largest folders, once a night, at the lowest priority."""

import ctypes
import heapq
import os
import sys
import threading
import time

NIGHT = 9 * 3600  # 9:00 UTC is 3 or 4 in the morning in Austin
LARGEST = 30
# A user can make folders and files without an end. Above these limits, the size is a part of the truth.
MOST_ENTRIES, DEEPEST = 5_000_000, 64
# The number of the system call ioprio_set. Python and the C library have no function for it.
_IOPRIO_SET = {"x86_64": 251, "aarch64": 30}


class LargeFolders:
    """Measures the folders in each folder of the config list `folders`."""

    def __init__(self, parents, now):
        self._parents = [parent.rstrip("/") for parent in parents]
        self._day = self._day_of(now)
        self._thread = None
        self._found = None

    @staticmethod
    def _day_of(now):
        return int((now - NIGHT) // 86400)

    def take(self, now):
        """The list of a finished night, one time, else None. Starts the work when it is time."""
        if self._parents and self._day_of(now) != self._day and not self._thread:
            self._day, self._found = self._day_of(now), None
            self._thread = threading.Thread(target=self._run, name="large-folders", daemon=True)
            self._thread.start()
        if not self._thread or self._thread.is_alive():
            return None
        self._thread, found = None, self._found
        return found

    def _run(self):
        os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 19)
        # 1: this thread. Class 3: the disk only when nobody else wants it.
        if ctypes.CDLL(None, use_errno=True).syscall(_IOPRIO_SET.get(os.uname().machine, -1), 1, 0, 3 << 13):
            print(f"no low disk priority: {os.strerror(ctypes.get_errno())}", file=sys.stderr)
        self._found = measure(self._parents)


def measure(parents, pause=time.sleep):
    """`path` and `used` bytes of the largest folders in `parents`, the largest first."""
    found = (one for parent in parents for one in _children(parent, set(parents), pause))
    return heapq.nlargest(LARGEST, found, key=lambda one: one["used"])


def _children(parent, skip, pause):
    folder = _open(parent)
    if folder is None:
        return
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                path = f"{parent}/{entry.name}"
                if entry.is_dir(follow_symlinks=False) and path not in skip:
                    walk = _Walk(skip, pause)
                    walk.add(folder, entry.name, path)
                    yield {"path": path, "used": walk.used, "person": None}
    finally:
        os.close(folder)


def _open(name, parent=None):
    """A folder itself, never what a link points to. None when it is gone or not ours to read."""
    try:
        return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    except OSError:
        return None


class _Walk:
    """Adds up the bytes on disk below one folder. Other disks do not count.

    Users own these folders, and we are root. So each step opens a folder from the one above it: a
    user who puts a link there in the middle of the walk cannot lead it away.
    """

    def __init__(self, skip, pause):
        self._skip, self._pause = skip, pause
        self._entries, self._worked = 0, time.thread_time()
        self.used = 0

    def add(self, parent, name, path, depth=1, device=None):
        folder = _open(name, parent)
        if folder is None:
            return
        try:
            here = os.fstat(folder).st_dev
            if device in (None, here):
                with os.scandir(folder) as entries:
                    for entry in entries:
                        if self._entries >= MOST_ENTRIES:
                            break
                        self._one(folder, entry, f"{path}/{entry.name}", depth, here)
        except OSError:  # somebody deletes while we look
            pass
        finally:
            os.close(folder)

    def _one(self, folder, entry, path, depth, device):
        self._entries += 1
        try:
            if not entry.is_dir(follow_symlinks=False):
                # A file with two names is half in each.
                stat = entry.stat(follow_symlinks=False)
                self.used += stat.st_blocks * 512 // max(stat.st_nlink, 1)
            elif depth < DEEPEST and path not in self._skip:
                self.add(folder, entry.name, path, depth + 1, device)
        except OSError:
            pass
        # Python runs one thread at a time. Short turns keep the queue quick.
        if time.thread_time() - self._worked > 0.01:
            self._pause(0.1)
            self._worked = time.thread_time()

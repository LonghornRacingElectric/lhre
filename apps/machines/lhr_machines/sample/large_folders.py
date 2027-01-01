"""Sizes of the largest folders, once a night, at the lowest priority."""

import ctypes
import os
import sys
import threading
import time

NIGHT = 9 * 3600  # 9:00 UTC is 3 or 4 in the morning in Austin
LARGEST = 30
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
        if ctypes.CDLL(None, use_errno=True).syscall(_IOPRIO_SET[os.uname().machine], 1, 0, 3 << 13):
            print(f"no low disk priority: {os.strerror(ctypes.get_errno())}", file=sys.stderr)
        self._found = measure(self._parents)


def measure(parents, pause=time.sleep):
    """`path` and `used` bytes of the largest folders in `parents`, the largest first."""
    found = []
    for parent in parents:
        for name in _entries(parent)[0]:
            path = f"{parent}/{name}"
            if path not in parents:
                found.append({"path": path, "used": _size(path, set(parents), pause), "person": None})
    return sorted(found, key=lambda one: -one["used"])[:LARGEST]


def _entries(path):
    """The folders in a folder, and the (inode, bytes) of each file."""
    folders, files = [], []
    try:
        with os.scandir(path) as entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    folders.append(entry.name)
                else:
                    stat = entry.stat(follow_symlinks=False)
                    files.append((stat.st_ino if stat.st_nlink > 1 else None, stat.st_blocks * 512))
    except (FileNotFoundError, PermissionError):  # somebody deletes while we look
        pass
    return folders, files


def _size(top, skip, pause):
    """The bytes on disk below a folder. A file with two names counts once. Other disks do not count."""
    try:
        device = os.lstat(top).st_dev
    except FileNotFoundError:
        return 0
    total, seen, todo, worked = 0, set(), [top], time.thread_time()
    while todo:
        path = todo.pop()
        folders, files = _entries(path)
        for inode, size in files:
            if inode not in seen:
                total += size
                if inode is not None:
                    seen.add(inode)
        for name in folders:
            below = f"{path}/{name}"
            if below not in skip and _device(below) == device:
                todo.append(below)
        # Python runs one thread at a time. Short turns keep the queue quick.
        if time.thread_time() - worked > 0.01:
            pause(0.1)
            worked = time.thread_time()
    return total


def _device(path):
    try:
        return os.lstat(path).st_dev
    except FileNotFoundError:
        return None

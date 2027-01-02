"""A small machine in a temporary folder, for the tests. The files have the form that hil and jet-sone gave."""

import contextlib
import ctypes
import json
import os
import pathlib
import socket
import tempfile
import threading
from unittest import mock

from lhre_machines.sample import Sampler

BOOT = 1_796_436_445
USERS = """root:x:0:0:root:/root:/bin/bash
lhr-runner:x:997:984::/var/lib/lhr-runner:/usr/sbin/nologin
sam:x:1000:1000:Sam:/home/sam:/bin/bash

+::::::
"""
_load = ctypes.CDLL


def _no_driver(name, **options):
    if name and "nvidia" in name:
        raise OSError("no driver")
    return _load(name, **options)


class FakeMachine:
    """Counters that a test moves by hand, and a Sampler that reads them."""

    def __init__(self, test, threads=48, uptime=1000.0):
        # A short path, because the name of a Unix socket has at most 107 characters.
        folder = tempfile.TemporaryDirectory(prefix="lhre")
        test.addCleanup(folder.cleanup)
        # Without this, a test on hil would read the real graphics card.
        driver = mock.patch.object(ctypes, "CDLL", _no_driver)
        driver.start()
        test.addCleanup(driver.stop)
        self.test, self.root, self.threads, self.uptime = test, pathlib.Path(folder.name), threads, uptime
        self.total, self.waited, self.usage = 500_000, 0, {}  # ticks, microseconds, {group: microseconds}
        self.put("proc/meminfo", "MemTotal:  64000 kB\nMemFree:  1000 kB\nMemAvailable:  24000 kB\n")
        self.put("proc/loadavg", "44.35 40.10 30.20 45/1226 1048992\n")
        self.put("proc/sys/kernel/random/boot_id", "b1\n")
        self.put("proc/mounts", "")
        self.put("etc/passwd", USERS)
        for top in ("system.slice", "user.slice"):
            self.group(top)
        self._clock()

    def put(self, path, text):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")

    def _clock(self):
        self.put("proc/uptime", f"{self.uptime:.2f} 98972035.07\n")
        # user nice system idle iowait irq softirq steal guest guest_nice
        nice, irq, softirq = self.total // 2, self.total // 10, self.total // 20
        cpus = "".join(f"cpu{n} 1 1 1 1 1 0 1 0 0 0\n" for n in range(self.threads))
        self.put("proc/stat", f"cpu  {self.total - nice - irq - softirq - 20} {nice} 20 {self.total * 7} "
                              f"{self.total * 3} {irq} {softirq} 0 0 0\n{cpus}"
                              f"intr 5 0 0\nbtime {BOOT}\nprocesses 9\n")
        self.put("proc/pressure/cpu", f"some avg10=0.25 avg60=0.14 avg300=0.13 total={self.waited}\n"
                                      "full avg10=0.00 avg60=0.00 avg300=0.00 total=0\n")

    def group(self, path, usage=0, pids=(), memory=0, cache=0):
        """Make a control group, and the groups above it. `usage` is in thread-seconds."""
        above = path.rpartition("/")[0]
        if above and above not in self.usage:
            self.group(above)
        self.usage[path] = int(usage * 1e6)
        base = f"sys/fs/cgroup/{path}"
        self._usage(path)
        self.put(f"{base}/cgroup.procs", "".join(f"{pid}\n" for pid in pids))
        self.memory(path, memory, cache)

    def memory(self, path, memory, cache=0, shared=0):
        """Bytes that a group uses, `shared` of them shared, and the file cache that the kernel adds to them."""
        self.put(f"sys/fs/cgroup/{path}/memory.current", f"{memory + cache}\n")
        self.put(f"sys/fs/cgroup/{path}/memory.stat",
                 f"anon {memory - shared}\nfile {cache}\nshmem {shared}\ninactive_file {cache // 2}\n"
                 f"active_file {cache - cache // 2}\nslab_reclaimable 0\nslab_unreclaimable 0\n")

    def _usage(self, path):
        self.put(f"sys/fs/cgroup/{path}/cpu.stat", f"usage_usec {self.usage[path]}\nuser_usec 1\nsystem_usec 1\n")

    def use(self, path, seconds):
        """A group and all groups above it use CPU, as the kernel counts it."""
        while path:
            self.usage[path] += round(seconds * 1e6)
            self._usage(path)
            path = path.rpartition("/")[0]

    def end(self, path):
        """The kernel deletes a group. Its time stays in the group above it."""
        folder = self.root / "sys/fs/cgroup" / path
        for file in folder.iterdir():
            file.unlink()
        folder.rmdir()
        del self.usage[path]

    def wait(self, seconds, busy, waited=0.0):
        """Time goes by, and the whole machine uses `busy` thread-seconds."""
        self.uptime += seconds
        self.total += round(busy * 100)
        self.waited += round(waited * 1e6)
        self._clock()

    def process(self, pid, words, ticks=0, started=50_000, nice=0, pages=100, cwd=None, uid=1000, name=None, own=0,
                shared=0):
        name = name or words[0].rpartition("/")[2][:15]
        self.put(f"proc/{pid}/stat", f"{pid} ({name}) R 1 1 1 0 -1 4194368 303 0 0 0 {ticks - ticks // 3} {ticks // 3} "
                                     f"0 0 {20 + nice} {nice} 1 0 {started} 2098499584 {pages} 18446744073709551615 1\n")
        self.put(f"proc/{pid}/cmdline", "\0".join(words) + "\0")
        self.put(f"proc/{pid}/status", f"Name:\t{name}\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n"
                                       f"RssAnon:\t  {own // 1024} kB\nRssFile:\t 77 kB\nRssShmem:\t  {shared // 1024} kB\n")
        link = self.root / f"proc/{pid}/cwd"
        if cwd and not link.is_symlink():
            link.symlink_to(cwd)

    def sampler(self, journal=lambda pid, at: [], **config):
        root = str(self.root)
        return Sampler({"name": "hil", **config}, lambda: BOOT + self.uptime, f"{root}/proc", f"{root}/sys", root, journal)

    def serve(self, path, answer):
        """A service on a Unix socket. `answer` gets the address of a request and returns (status, value)."""
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        listener = socket.socket(socket.AF_UNIX)
        listener.bind(str(file))
        listener.listen()

        def run():
            while True:
                try:
                    connection = listener.accept()[0]
                except OSError:
                    return
                with connection, contextlib.suppress(ConnectionError):
                    status, value = answer(connection.recv(65536).decode().split()[1])
                    connection.sendall(f"HTTP/1.0 {status} Any\r\nContent-Type: x\r\n\r\n{json.dumps(value)}".encode())

        thread = threading.Thread(target=run, daemon=True)
        thread.start()

        def stop():
            listener.shutdown(socket.SHUT_RDWR)
            listener.close()
            thread.join()
            os.unlink(file)

        self.test.addCleanup(stop)
        return stop

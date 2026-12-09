#!/usr/bin/env python3
"""Sample tailscaled CPU (% of one core) and whole-machine CPU once a second. Read-only."""
import os
import sys
import time

secs = int(sys.argv[1])
pid = next(p for p in os.listdir('/proc') if p.isdigit() and open(f'/proc/{p}/comm').read().strip() == 'tailscaled')
hz = os.sysconf('SC_CLK_TCK')
ncpu = os.cpu_count()


def proc_ticks():
    f = open(f'/proc/{pid}/stat').read().rsplit(')', 1)[1].split()
    return int(f[11]) + int(f[12])


def sys_ticks():
    v = [int(x) for x in open('/proc/stat').readline().split()[1:]]
    return sum(v), v[3] + v[4]


p0, (t0, i0) = proc_ticks(), sys_ticks()
for k in range(secs):
    time.sleep(1)
    p1, (t1, i1) = proc_ticks(), sys_ticks()
    ts = 100.0 * (p1 - p0) / hz
    busy = 100.0 * (1 - (i1 - i0) / max(1, t1 - t0))
    print(f'cpu t={k + 1}s tailscaled={ts:.0f}%_of_one_core machine={busy:.0f}%_of_{ncpu}_cores', flush=True)
    p0, t0, i0 = p1, t1, i1

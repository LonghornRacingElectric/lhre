"""Sample each ROS process's CPU time, its main thread's and its RSS every N s.

    python3 procsample.py OUT.csv [interval_s]

Writes t,name,pid,cpu_s,main_cpu_s,rss_mb. cpu_s is the whole process
(user+system, all threads, cumulative); main_cpu_s is its main thread, which
in a Python node runs the executor: taking and deserializing messages, then
the callbacks. The middleware's own threads are the difference. A node's
load over a window is the difference between two samples. Adapted from the
12/2 benchmark's procsample.py, which had no per-thread column.
"""
import os
import sys
import time

TICK = os.sysconf('SC_CLK_TCK')
PAGE = os.sysconf('SC_PAGE_SIZE')
KEEP = ('ros', 'lhr', 'python3')


def name_of(argv):
    """Short label: the executable, plus the node name when it has one."""
    exe = os.path.basename(argv[0])
    if exe.startswith('python') and len(argv) > 1:
        exe = os.path.basename(argv[1]) if not argv[1].startswith('-') else ' '.join(argv[1:3])
    if exe == 'ros2' and len(argv) > 1:
        exe = 'ros2 ' + argv[1]
    for a in argv:
        if a.startswith('__node:='):
            return f'{exe}[{a[8:]}]'
    return exe


def cpu_of(path):
    with open(path) as s:
        fields = s.read().rsplit(')', 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / TICK, int(fields[21]) * PAGE / 2**20


def main():
    out, interval = sys.argv[1], float(sys.argv[2]) if len(sys.argv) > 2 else 1.
    me = os.getpid()
    with open(out, 'a', buffering=1) as f:
        if f.tell() == 0:
            f.write('t,name,pid,cpu_s,main_cpu_s,rss_mb\n')
        while True:
            now = time.time()
            for pid in os.listdir('/proc'):
                if not pid.isdigit() or int(pid) == me:
                    continue
                try:
                    with open(f'/proc/{pid}/cmdline', 'rb') as c:
                        argv = [a.decode(errors='replace') for a in c.read().split(b'\0') if a]
                    if not argv or not any(k in ' '.join(argv[:3]) for k in KEEP):
                        continue
                    cpu, rss = cpu_of(f'/proc/{pid}/stat')
                    main_cpu, _ = cpu_of(f'/proc/{pid}/task/{pid}/stat')
                except (OSError, IndexError, ValueError):
                    continue
                f.write(f'{now:.2f},{name_of(argv).replace(",", ";")},{pid},'
                        f'{cpu:.2f},{main_cpu:.2f},{rss:.0f}\n')
            time.sleep(interval)


if __name__ == '__main__':
    main()

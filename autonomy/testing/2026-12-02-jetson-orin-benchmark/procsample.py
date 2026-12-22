"""Sample per-process CPU time every N s so the gate's load splits into sim vs stack.

    python3 procsample.py OUT.csv [interval_s]
Writes t,name,pid,cpu_s,rss_mb for every process whose command line looks like
the stack (ROS nodes, gz sim, bridges). cpu_s is cumulative user+system time,
so a node's load over a window is the difference between two samples.
"""
import os
import sys
import time

TICK = os.sysconf('SC_CLK_TCK')
PAGE = os.sysconf('SC_PAGE_SIZE')
KEEP = ('ros', 'gz', 'lhr', 'ign', 'rviz', 'parameter_bridge', 'python3')


def name_of(argv):
    """Short label: the node executable, not the interpreter."""
    if not argv:
        return ''
    exe = os.path.basename(argv[0])
    if exe.startswith('python') and len(argv) > 1:
        exe = os.path.basename(argv[1]) if not argv[1].startswith('-') else ' '.join(argv[1:3])
    if exe == 'gz' and len(argv) > 1:
        exe = 'gz ' + argv[1]
    if exe == 'ros2' and len(argv) > 1:
        exe = 'ros2 ' + argv[1]
    for a in argv:
        if a.startswith('__node:='):
            return f'{exe}[{a[8:]}]'
    return exe


def main():
    out, interval = sys.argv[1], float(sys.argv[2]) if len(sys.argv) > 2 else 5.
    me = os.getpid()
    with open(out, 'a', buffering=1) as f:
        if f.tell() == 0:
            f.write('t,name,pid,cpu_s,rss_mb\n')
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
                    with open(f'/proc/{pid}/stat') as s:
                        fields = s.read().rsplit(')', 1)[1].split()
                    cpu = (int(fields[11]) + int(fields[12])) / TICK
                    rss = int(fields[21]) * PAGE / 2**20
                except (OSError, IndexError, ValueError):
                    continue
                f.write(f'{now:.1f},{name_of(argv).replace(",", ";")},{pid},{cpu:.2f},{rss:.0f}\n')
            time.sleep(interval)


if __name__ == '__main__':
    main()

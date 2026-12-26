"""Log each pause of a live test, and print the log of a test that fails."""
import glob, os, re, time
import pytest

OUT = '/tmp/diag.txt'
def say(*a, **k):
    with open(OUT, 'a') as f: print(*a, file=f, **k)

def others():
    """Every process, with the CPU time that it used, that is not of this test."""
    out = []
    for p in glob.glob('/proc/[0-9]*'):
        try:
            c = open(p + '/cmdline').read().replace('\0', ' ')[:110]; s = open(p + '/stat').read().rsplit(')', 1)[1].split()
            shm = 'fastrtps' in open(p + '/maps').read()
            out.append(f'{p[6:]} ppid {s[1]} cpu {(int(s[11]) + int(s[12])) / 100:.1f}s dds {shm} {c}')
        except OSError: pass
    return out

def ports():
    out = []
    for f in sorted(glob.glob('/dev/shm/fastrtps_port*')):
        if not f.endswith(('_el', '_sl')):
            try: out.append(f'{f[22:]}:{os.stat(f).st_size}')
            except OSError: pass
    return ' '.join(out)

@pytest.fixture(autouse=True)
def diag(request, tmp_path, monkeypatch):
    monkeypatch.setenv('PUBLOG', str(tmp_path / 'pub')); monkeypatch.setenv('SLEEPLOG', str(tmp_path / 'sleep'))
    before = ports()
    here = others(); cpu0 = open('/proc/stat').readline().split()[1:9]; t0 = time.time()
    if 'watch' in request.fixturenames:
        monkeypatch.setenv('LD_PRELOAD', os.environ['SHIM'])
        if 'without_sensors' in request.node.name: say('PROCESSES', *here, sep='\n   P ')
    threads = sorted(open(t).read().strip() for t in glob.glob('/proc/self/task/*/comm'))
    watch = request.getfixturevalue('watch') if 'watch' in request.fixturenames else None
    if watch:
        spin = watch.executor.spin_once; watch.sizes = []
        def once(**k):
            if len(watch.sizes) < 40 and (not watch.sizes or time.monotonic() - watch.sizes[-1][0] > 0.5):
                watch.sizes.append((time.monotonic(), ports()))
            return spin(**k)
        watch.executor.spin_once = once
    yield
    if not watch: return
    cpu1 = open('/proc/stat').readline().split()[1:9]; d = [int(b) - int(a) for a, b in zip(cpu0, cpu1)]
    say(f'\nCPU {request.node.name} busy {100 - 100 * (d[3] + d[4]) / max(1, sum(d)):.0f} % steal {100 * d[7] / max(1, sum(d)):.1f} %')
    lines = []
    for n in ('pub', 'sleep'):
        if (tmp_path / n).exists(): lines += (tmp_path / n).read_text().splitlines()
    lines = [l for l in lines if 'want 0.100' not in l]
    lines.sort(key=lambda l: float(re.search(r'mono (\S+)', l)[1]))
    odd = sorted({p for _, s in watch.sizes for p in s.split() if not p.endswith(':206000')})
    failed = getattr(request.node, 'rep_call', None) and request.node.rep_call.failed
    worst = max([float(re.search(r'took (\S+)', l)[1]) for l in lines if '/cones' not in l and l.startswith('PUB')] or [0])
    say(f'\nDIAG {request.node.name} {"FAILED" if failed else "ok"} checks {sum("SLEEP" in l for l in lines)} worst publish {worst:.3f} odd ports {odd} before [{before}] threads {len(threads)}')
    if failed or worst > 0.09 or sum('SLEEP' in l for l in lines) > 1:
        for l in lines: say('   D', l.strip())
        for name, seen in (('faults', watch.faults), ('states', watch.states)):
            last = None
            for t, v in seen:
                if v != last: say(f'   D {name} {t:.3f} {v}')
                last = v
        say('   D threads', threads)

@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    out = yield; setattr(item, 'rep_' + call.when, out.get_result())

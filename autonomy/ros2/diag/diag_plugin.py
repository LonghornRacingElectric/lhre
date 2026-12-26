"""Log each pause of a live test, and print the log of a test that fails."""
import glob, os, re, time
import pytest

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
    lines = []
    for n in ('pub', 'sleep'):
        if (tmp_path / n).exists(): lines += (tmp_path / n).read_text().splitlines()
    lines = [l for l in lines if 'want 0.100' not in l]
    lines.sort(key=lambda l: float(re.search(r'mono (\S+)', l)[1]))
    odd = sorted({p for _, s in watch.sizes for p in s.split() if not p.endswith(':206000')})
    failed = getattr(request.node, 'rep_call', None) and request.node.rep_call.failed
    worst = max([float(re.search(r'took (\S+)', l)[1]) for l in lines if '/cones' not in l and l.startswith('PUB')] or [0])
    print(f'\nDIAG {request.node.name} {"FAILED" if failed else "ok"} checks {sum("SLEEP" in l for l in lines)} worst publish {worst:.3f} odd ports {odd} before [{before}] threads {len(threads)}')
    if failed or worst > 0.09:
        for l in lines: print('   D', l.strip())
        for name, seen in (('faults', watch.faults), ('states', watch.states)):
            last = None
            for t, v in seen:
                if v != last: print(f'   D {name} {t:.3f} {v}')
                last = v
        print('   D threads', threads)

@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    out = yield; setattr(item, 'rep_' + call.when, out.get_result())

"""Start the car stack and the fake car again and again. Print each start that trips or pauses."""
import os, pathlib, random, re, sys, tempfile, time, subprocess, signal
here = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(here.parent / 'src/lhr_jetson/test'))
os.environ.pop('ROS_DOMAIN_ID', None); os.environ['ROS_AUTOMATIC_DISCOVERY_RANGE'] = 'LOCALHOST'
import test_car_launch as T
from diagnostic_msgs.msg import DiagnosticStatus
course, seed, minutes = sys.argv[1], int(sys.argv[2]), float(sys.argv[3])
end = time.monotonic() + 60 * minutes
runs = trips = pauses = 0
MGR = here.parent / 'install/lhr_teleop/lib/lhr_teleop/teleop_bridge_cpp'
while time.monotonic() < end:
    for _ in range(seed):  # the files of a killed node, as the test before leaves them
        p = subprocess.Popen([MGR], env={**os.environ, 'ROS_DOMAIN_ID': '227'}, stdout=-3, stderr=-3)
        time.sleep(1.0); p.kill(); p.wait()
    d = pathlib.Path(tempfile.mkdtemp())
    os.environ.update(ROS_LOG_DIR=str(d / 'ros'), PUBLOG=str(d / 'pub'), SLEEPLOG=str(d / 'sleep'))
    w = T.Watch(d); live = []
    w.node.create_subscription(DiagnosticStatus, '/lhr/safety/status', lambda m: live.append((time.monotonic(), m.message, [(v.key, v.value) for v in m.values])), 100)
    out = []
    try:
        log = w.car(); w.fake_car(course); t0 = time.monotonic()
        try:
            w.select({'supports': 'inspection'}.get(course, course))
            w.wait(lambda: w.state() == 'READY', 60)
            ready = time.monotonic() - t0
            w.spin(5.5)
        except AssertionError as e:
            ready = -1; out.append('ASSERT ' + str(e).splitlines()[0])
        text = log.read_text()
        fake = (d / '1.log').read_text()
        t_fake = float(re.search(r'\[(\d+\.\d+)\] \[inertial_sim\]', fake)[1])
        for m in re.finditer(r'\[(\d+\.\d+)\] \[safety_node\]: Safety trip: (.*)', text):
            out.append(f'TRIP {m[2]} {float(m[1]) - t_fake:.2f} s after the fake IMU was ready')
        tripped = any(o.startswith(('TRIP', 'ASSERT')) for o in out)
        for name, seen in (('safety status', w.faults), ('command', w.commands), ('mission', w.states)):
            steps = sorted(b[0] - a[0] for a, b in zip(seen, seen[1:]))
            usual = steps[len(steps) // 2] if steps else 0
            for a, b in zip(seen, seen[1:]):
                if b[0] - a[0] > usual + 0.09:
                    out.append(f'GAP {name} at {a[0] - t0:.2f}: {b[0] - a[0]:.3f}, usual {usual:.3f}')
        long_sleep = [l for l in ((d / 'sleep').read_text().splitlines() if (d / 'sleep').exists() else []) if 'want 0.100' not in l]
        for l in long_sleep:
            t = float(re.search(r'mono (\S+)', l)[1])
            out.append(re.sub(r'mono \S+', f'at {t - t0:.3f}', l).strip())
        out += (d / 'pub').read_text().splitlines() if (d / 'pub').exists() else []
        if tripped:
            last = None
            for t, message, values in live:
                now = (message, tuple(v for v in values if 'live' in v[0] or 'fault' in v[0]))
                if now != last:
                    out.append(f'STATUS {t - t0:.2f} {now}')
                last = now
            out += [l for l in text.splitlines() if 'pid [' in l] + [l for l in fake.splitlines() if 'pid [' in l]
    finally:
        w.close()
    runs += 1; trips += tripped
    n = len(long_sleep); worst = max([float(x.split()[-1]) for x in out if x.strip().startswith('SLOW')] or [0])
    print(f'start {runs}: ready {ready:.1f}{" TRIPPED" if tripped else ""}, checks {n}, slowest publish {worst:.3f}, {re.search("shm_clean.*", text)[0] if "shm_clean" in text else ""}', flush=True)
    if tripped or worst > 0.09 or any(o.startswith('GAP') for o in out):
        print('\n'.join('    ' + o for o in out), flush=True)
print(f'TOTAL {course} seed {seed}: {trips} of {runs} starts tripped')

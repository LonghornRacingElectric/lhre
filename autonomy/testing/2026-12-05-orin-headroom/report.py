"""Turn headroom.sh runs into per-node and per-run tables.

    python3 report.py RUN_DIR... [--csv results.csv]

Everything is measured over the replay window (the player's first to last
message). Per node:
  cpu       the whole process's CPU (all threads, /proc) in cores
  main      its main thread's CPU in cores. A Python node runs its executor
            there: taking and deserializing every message, then every
            callback, one at a time. At 1.0 the node cannot keep up however
            many cores are free. (The C++ safety_node is reported by cpu.)
  cb        its callbacks' wall time over the window (cbtime), the part of
            main spent in the node's own code
  headroom  1 / main: how much heavier the node's work could get before its
            thread saturates, on average
  deadline  period / tick p99: how much longer its slowest ticks could get
            before they overrun the period. Below 1 the node skips ticks
            however much average headroom it has
  tick      the main timer's callback wall time, p50 / p99 / max, against
            its period, the node's deadline. For the detector, only ticks
            that processed a scan
  ticks     main-timer calls against the number the period allows. For the
            detector that includes calls that found no new scan; the scans
            it processed are a per-run column
  late      main-timer ticks that overran their period or started more than
            half a period late
Per run: scans the detector processed, scan-to-command age (see age()),
the stack's cores, power, GPU and memory from tegrastats, and the mission
and safety events with their times from the start of the replay.
"""
import argparse
import bisect
import csv
from collections import defaultdict
import json
from pathlib import Path
import re
import time

# Node -> the timer that does its work (substring of the cbtime key).
MAIN_TIMER = {
    'lidar_cone_detector': '_process',
    'camera_lidar_fusion': '_process',
    'camera_color_classifier': '_process',
    'ekf_node': '_step',
    'track_builder': '_on_timer',
    'skidpad_planner': '_tick',
    'pure_pursuit': '_control_loop',
    'mission_manager': '_tick',
}
ORDER = ['lidar_cone_detector', 'camera_lidar_fusion', 'camera_color_classifier', 'ekf_node',
         'track_builder', 'skidpad_planner', 'pure_pursuit', 'mission_manager', 'safety_node']
# A detector tick shorter than this processed no scan: none was waiting, or
# its scan-time pose had not arrived (2 to 3 ms at the lowest pinned clock).
IDLE_TICK_NS = 5_000_000
NAN = float('nan')
CPP_SCAN = re.compile(r'\bLHR_HEADROOM_SCAN scan_ns=([0-9]+) map_ns=([0-9]+)(?:\s|\x1b|$)')
CPP_PATH = re.compile(r'\bLHR_HEADROOM_PATH map_ns=([0-9]+) path_ns=([0-9]+)(?:\s|\x1b|$)')
CPP_CMD = re.compile(r'\bLHR_HEADROOM_CMD path_ns=([0-9]+) cmd_ns=([0-9]+)(?:\s|\x1b|$)')


def kv(path):
    out = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if '=' in line:
                k, v = line.split('=', 1)
                out.setdefault(k, v) if k != 'died' else out.update(died=out.get('died', '') + v)
    return out


def q(values, f):
    values = sorted(values)
    return values[min(len(values) - 1, int(f * len(values)))] if values else NAN


def load_cb(path, t0, t1):
    rows = defaultdict(list)
    with open(path) as f:
        for row in csv.DictReader(f):
            start = int(row['start_ns'])
            rows[row['key']].append((start, int(row['wall_ns']), int(row['cpu_ns']),
                                     int(row['stamp_ns']), t0 <= start < t1))
    return {k: sorted(v) for k, v in rows.items()}


def proc_window(path, t0, t1):
    """Per node: process cores, main-thread cores and max RSS over [t0, t1]."""
    samples = defaultdict(list)
    with open(path) as f:
        for row in csv.DictReader(f):
            samples[(row['name'], row['pid'])].append(
                (float(row['t']), float(row['cpu_s']), float(row.get('main_cpu_s') or 'nan'),
                 float(row['rss_mb'])))
    out = {}
    for (name, _), rows in samples.items():
        inside = [r for r in rows if t0 / 1e9 - 0.6 <= r[0] <= t1 / 1e9 + 0.6]
        if len(inside) < 2:
            continue
        m = re.search(r'\[(.+)\]$', name)
        node = m.group(1) if m else name
        if node.endswith('_tf'):
            node = 'static TFs'
        span = inside[-1][0] - inside[0][0]
        cpu = (inside[-1][1] - inside[0][1]) / span
        main = (inside[-1][2] - inside[0][2]) / span
        rss = max(r[3] for r in inside)
        prev = out.get(node, (0.0, 0.0, 0.0))
        out[node] = (prev[0] + cpu, prev[1] + main, prev[2] + rss)
    return out


def tegra(path, t0, t1):
    rows = defaultdict(list)
    if not path.exists():
        return rows
    for line in path.read_text().splitlines():
        m = re.match(r'(\d\d-\d\d-\d{4} \d\d:\d\d:\d\d)', line)
        if not m:
            continue
        t = time.mktime(time.strptime(m.group(1), '%m-%d-%Y %H:%M:%S'))
        if not t0 / 1e9 <= t <= t1 / 1e9:
            continue
        g = re.search(r'GR3D_FREQ (\d+)%', line)
        if g:
            rows['gr3d'].append(int(g.group(1)))
        total = 0.0
        for rail in ('VDD_GPU_SOC', 'VDD_CPU_CV', 'VIN_SYS_5V0'):
            r = re.search(rail + r' (\d+)mW', line)
            if r:
                total += int(r.group(1)) / 1000
        rows['watts'].append(total)
        r = re.search(r'RAM (\d+)/', line)
        if r:
            rows['ram_mb'].append(int(r.group(1)))
        c = re.search(r'CPU \[([^\]]*)\]', line)
        if c:
            loads = [int(x.split('%')[0]) for x in c.group(1).split(',') if '%' in x]
            rows['busy_cores'].append(sum(loads) / 100)
        r = re.search(r'tj@([\d.]+)C', line)
        if r:
            rows['tj'].append(float(r.group(1)))
    return rows


def last_before(rows, t):
    """The last row (sorted by start) that started before t, or None."""
    i = bisect.bisect_left(rows, (t,))
    return rows[i - 1] if i else None


def tick_holding(rows, t):
    """The timer tick whose callback was running at t (a publish inside it)."""
    row = last_before(rows, t + 1)
    return row if row and row[0] <= t <= row[0] + row[1] + 1_000_000 else None


def timer_key(cb, node):
    return next((k for k in cb.get(node, {}) if k.startswith('timer:')
                 and MAIN_TIMER.get(node, '?') in k), None)


def scan_behind(detector, tick):
    """
    The cloud callback of the scan that a Python detector tick processed.

    The newest scan can wait for its pose while the tick processes an older
    one, so follow the receive time that the detector publishes with its map.
    Recordings without that row fall back to the newest scan.
    """
    clouds = detector.get('sub:/lhr/lidar/points', [])
    received = last_before(detector.get('pub:/lhr/sensor/cones_detected/scan_received', []),
                           tick[0] + tick[1] + 1)
    if received and received[0] >= tick[0]:
        return tick_holding(clouds, received[3])
    return last_before(clouds, tick[0])


def map_behind(planner, cone_key, tick):
    """
    The cone-map callback behind the path that a Python planner tick published.

    The skidpad planner keeps its layout when a map does not fit, so follow
    the last layout it published. The track builder uses its newest map.
    """
    maps = planner.get(cone_key, [])
    layouts = planner.get('pub:/lhr/skidpad/layout')
    if layouts is None:
        return last_before(maps, tick[0])
    layout = last_before(layouts, tick[0])
    return layout and tick_holding(maps, layout[0])


def age(cb, probe, cpp_maps=None, cpp_paths=None, cpp_commands=None):
    """
    Ages in ms of the newest scan behind each command in the probe's log.

    Each stage names its input: a C++ node by the stamps in its trace lines
    (cpp_maps, cpp_paths and cpp_commands, None for a Python node), a Python
    node by the callback logs. A command with a missing or ambiguous link,
    or with no target on a path, has no age.
    """
    planner = 'track_builder' if 'track_builder' in cb else 'skidpad_planner'
    planner_callbacks = cb.get(planner, {})
    cone_topics = ('sub:/lhr/perception/cones_classified', 'sub:/lhr/sensor/cones_detected')
    cone_key = next((topic for topic in cone_topics if topic in planner_callbacks), None)
    pursuit_callbacks = cb.get('pure_pursuit', {})
    detector_callbacks = cb.get('lidar_cone_detector', {})
    # Only old recordings, from before cbtime watched this topic, have no
    # lookahead rows. They cannot tell a stop from path following.
    targets = pursuit_callbacks.get('pub:/lhr/control/lookahead')
    followed = None if targets is None else {row[3] for row in targets}
    ages = []
    for _, stamp in probe.get('/lhr/vehicle/cmd', []):
        if cpp_commands is None:
            if followed is not None and stamp not in followed:
                continue
            tick = tick_holding(pursuit_callbacks.get(timer_key(cb, 'pure_pursuit'), []), stamp)
            path = tick and last_before(
                pursuit_callbacks.get('sub:/lhr/track/centerline', []), tick[0])
            path_stamp = path[3] if path and tick[4] else None
        else:
            path_stamp = cpp_commands.get(stamp)
        if not path_stamp:
            continue
        if cpp_paths is None:
            tick = tick_holding(planner_callbacks.get(timer_key(cb, planner), []), path_stamp)
            cones = tick and map_behind(planner_callbacks, cone_key, tick)
            map_stamp = cones[3] if cones and 0 < cones[3] <= cones[0] else None
        else:
            map_stamp = cpp_paths.get(path_stamp)
        if not map_stamp:
            continue
        if cpp_maps is None:
            tick = tick_holding(
                detector_callbacks.get(timer_key(cb, 'lidar_cone_detector'), []), map_stamp)
            cloud = tick and scan_behind(detector_callbacks, tick)
            scan = cloud[3] if cloud else None
        else:
            scan = cpp_maps.get(map_stamp)
        if scan is not None and 0 < scan <= stamp:
            ages.append((stamp - scan) / 1e6)
    return ages


def cpp_path_and_command_links(path, t0, t1):
    """Index C++ links by output stamp and exclude ambiguous or missing sources."""
    if not path.is_file():
        return None, None
    paths, commands = defaultdict(set), defaultdict(set)
    with path.open(errors='replace') as log:
        for line in log:
            if match := CPP_PATH.search(line):
                source, output = map(int, match.groups())
                paths[output].add(source)
            elif match := CPP_CMD.search(line):
                source, output = map(int, match.groups())
                commands[output].add(source)

    def unique(links):
        if not links:
            return None
        return {stamp: next(iter(sources)) for stamp, sources in links.items()
                if len(sources) == 1 and 0 < next(iter(sources)) <= stamp}

    command_links = unique(commands)
    if command_links is not None:
        command_links = {stamp: source for stamp, source in command_links.items()
                         if t0 <= stamp < t1}
    return unique(paths), command_links


def cpp_scans(path, t0, t1):
    """Count C++ scans in the replay window and index maps by publication stamp."""
    if not path.is_file():
        return None, {}
    scans = set()
    maps = defaultdict(set)
    saw_scan = False
    with path.open(errors='replace') as log:
        for line in log:
            match = CPP_SCAN.search(line)
            if not match:
                continue
            scan, published = map(int, match.groups())
            if not scan:
                continue
            saw_scan = True
            if t0 <= scan < t1:
                scans.add(scan)
            if published:
                maps[published].add(scan)
    unique_maps = {}
    for stamp, sources in maps.items():
        if len(sources) == 1:
            scan = next(iter(sources))
            if scan <= stamp:
                unique_maps[stamp] = scan
    return len(scans) if saw_scan else None, unique_maps


def scans_processed(cb):
    """Count distinct scans, or return None if the callback trace is absent."""
    detector = cb.get('lidar_cone_detector', {})
    ticks = detector.get(timer_key(cb, 'lidar_cone_detector'))
    if ticks is None or 'sub:/lhr/lidar/points' not in detector:
        return None
    used = set()
    for tick in ticks:
        if tick[4] and tick[1] >= IDLE_TICK_NS:
            cloud = scan_behind(detector, tick)
            if cloud:
                used.add(cloud[0])
    return len(used)


def node_rows(cb, t0, t1):
    window = (t1 - t0) / 1e9
    rows = {}
    for node, keys in cb.items():
        row = {'cb': sum(r[1] for rs in keys.values() for r in rs if r[4]) / 1e9 / window,
               'last_s': (max((rs[-1][0] for rs in keys.values() if rs), default=t0) - t0) / 1e9}
        timer = timer_key(cb, node)
        if timer:
            period_ms = float(timer.split(':')[1])
            ticks = [r for r in keys[timer] if r[4]]
            walls = [r[1] / 1e6 for r in ticks]
            if node == 'lidar_cone_detector':
                walls = [w for w in walls if w * 1e6 >= IDLE_TICK_NS]
            gaps = [(b[0] - a[0]) / 1e6 for a, b in zip(ticks, ticks[1:], strict=False)]
            late = sum(g > 1.5 * period_ms for g in gaps) + sum(
                r[1] / 1e6 > period_ms for r in ticks)
            row.update({'period_ms': period_ms, 'ticks': len(ticks),
                        'expected': window * 1000 / period_ms,
                        'tick_p50': q(walls, .5), 'tick_p99': q(walls, .99),
                        'tick_max': max(walls, default=NAN), 'late': late})
        rows[node] = row
    return rows


def run(path):
    meta = kv(path / 'machine.txt')
    player = json.loads((path / 'player.json').read_text())
    probe = json.loads((path / 'probe.json').read_text()) if (path / 'probe.json').exists() else {}
    t0, t1 = player['start_ns'], player['end_ns']
    cb = {p.stem: load_cb(p, t0, t1) for p in (path / 'cb').glob('*.csv')}
    procs = proc_window(path / 'proc.csv', t0, t1)
    nodes = node_rows(cb, t0, t1)
    processed, cpp_maps = cpp_scans(path / 'launch.log', t0, t1)
    if processed is None:
        processed = scans_processed(cb)
        cpp_maps = None
    cpp_paths, cpp_commands = cpp_path_and_command_links(path / 'launch.log', t0, t1)
    ages = age(cb, probe.get('timed', {}), cpp_maps, cpp_paths, cpp_commands)
    scans = player['sent'].get('/lhr/lidar/points', 0)
    tg = tegra(path / 'tegrastats.log', t0, t1)
    mode = re.search(r'NV Power Mode: (\S+)', meta.get('nvpmodel', ''))
    window = (t1 - t0) / 1e9

    def mean(k):
        return sum(tg[k]) / len(tg[k]) if tg[k] else NAN
    stopped = [n for n, r in nodes.items() if r['last_s'] < window - 1.0]
    summary = {
        'label': path.name, 'mode': mode.group(1) if mode else '?',
        'cap_mhz': f"{int(meta['cap_khz']) / 1000:g}" if meta.get('cap_khz') else '-',
        'window_s': window,
        'scans': scans, 'kept': processed / scans if scans and processed is not None else NAN,
        'age_p50': q(ages, .5), 'age_p95': q(ages, .95), 'age_max': max(ages, default=NAN),
        'cmds': len(ages),
        'stack_cpu': sum(v[0] for k, v in procs.items() if k in ORDER or k == 'static TFs'),
        'harness_cpu': sum(v[0] for k, v in procs.items() if k in ('player.py', 'probe.py')),
        'watts_mean': mean('watts'), 'watts_max': max(tg['watts'], default=NAN),
        'gr3d_mean': mean('gr3d'), 'ram_mb': max(tg['ram_mb'], default=NAN),
        'tj_max': max(tg['tj'], default=NAN),
        # Busy topics only: the seed odometry's 50 messages make p99 a max.
        'player_late_p99': max(((v['p99'] or 0) for t, v in player['late_ms'].items()
                                if player['sent'].get(t, 0) >= 200), default=NAN),
        'events': ', '.join(f'{(t - t0) / 1e9:.1f} s {k}={v}'
                            for t, k, v in probe.get('events', [])),
        'stopped_early': ' '.join(stopped),
    }
    per_node = []
    for node in ORDER + ['static TFs']:
        if node not in nodes and node not in procs:
            continue
        n = nodes.get(node, {})
        cpu, main, rss = procs.get(node, (NAN, NAN, NAN))
        bound = main if node in MAIN_TIMER else cpu
        per_node.append({'label': path.name, 'node': node, 'cpu': cpu, 'main': main,
                         'cb': n.get('cb', NAN), 'rss_mb': rss,
                         'headroom': 1 / bound if bound > 0 else NAN,
                         'deadline': (n['period_ms'] / n['tick_p99']
                                      if n.get('tick_p99', 0) > 0 else NAN),
                         **{k: n.get(k, NAN) for k in (
                             'period_ms', 'ticks', 'expected', 'tick_p50', 'tick_p99',
                             'tick_max', 'late')}})
    return summary, per_node


def fmt(v, spec='.2f'):
    if isinstance(v, float):
        return '-' if v != v else format(v, spec)
    return str(v)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('runs', nargs='+', type=Path)
    parser.add_argument('--csv', type=Path)
    args = parser.parse_args()
    summaries, nodes = [], []
    for path in args.runs:
        if not (path / 'player.json').exists():
            continue
        s, n = run(path)
        summaries.append(s)
        nodes.extend(n)
    print('| Run | Mode | Cap MHz | Scans processed | Scan-to-cmd age p50 / p95 / max ms | '
          'Stack cores | Harness cores | W mean / max | GR3D | RAM MB | Tj max |')
    print('| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |')
    for s in summaries:
        kept = fmt(100 * s['kept'], '.0f')
        kept = f'{kept}%' if kept != '-' else kept
        print(f"| {s['label']} | {s['mode']} | {s['cap_mhz']} | {kept} | "
              f"{fmt(s['age_p50'], '.0f')} / {fmt(s['age_p95'], '.0f')} / {fmt(s['age_max'], '.0f')} | "
              f"{fmt(s['stack_cpu'])} | {fmt(s['harness_cpu'])} | "
              f"{fmt(s['watts_mean'], '.1f')} / {fmt(s['watts_max'], '.1f')} | "
              f"{fmt(s['gr3d_mean'], '.0f')}% | {fmt(s['ram_mb'], '.0f')} | {fmt(s['tj_max'], '.1f')} |")
    print()
    for s in summaries:
        print(f"- {s['label']}: window {s['window_s']:.1f} s, {s['cmds']} commands traced, "
              f"player late p99 {s['player_late_p99']:.1f} ms; "
              f"stopped early: {s['stopped_early'] or 'none'}; events: {s['events']}")
    print()
    print('| Run | Node | CPU cores | Main thread | Callbacks | Headroom | Deadline | '
          'Period ms | Tick p50 / p99 / max ms | Ticks / expected | Late | RSS MB |')
    print('| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |')
    for n in nodes:
        print(f"| {n['label']} | {n['node']} | {fmt(n['cpu'])} | {fmt(n['main'])} | "
              f"{fmt(n['cb'])} | {fmt(n['headroom'], '.1f')} | {fmt(n['deadline'], '.1f')} | "
              f"{fmt(n['period_ms'], '.0f')} | "
              f"{fmt(n['tick_p50'], '.1f')} / {fmt(n['tick_p99'], '.1f')} / {fmt(n['tick_max'], '.1f')} | "
              f"{fmt(n['ticks'], '.0f')} / {fmt(n['expected'], '.0f')} | {fmt(n['late'], '.0f')} | "
              f"{fmt(n['rss_mb'], '.0f')} |")
    if args.csv:
        with open(args.csv, 'w', newline='') as f:
            writer = csv.writer(f, lineterminator='\n')
            writer.writerow(['run', 'mode', 'cap_mhz', 'node', 'cpu_cores', 'main_thread_cores',
                             'callback_share', 'headroom', 'deadline_headroom',
                             'period_ms', 'tick_p50_ms', 'tick_p99_ms', 'tick_max_ms',
                             'ticks', 'expected_ticks', 'late_ticks', 'rss_mb',
                             'scans_processed', 'age_p50_ms', 'age_p95_ms', 'age_max_ms',
                             'stack_cores', 'watts_mean', 'watts_max', 'gr3d_mean'])
            by_label = {s['label']: s for s in summaries}
            for n in nodes:
                s = by_label[n['label']]
                writer.writerow([n['label'], s['mode'], s['cap_mhz'], n['node']] + [
                    fmt(n[k], '.3f') for k in ('cpu', 'main', 'cb', 'headroom', 'deadline',
                                               'period_ms', 'tick_p50', 'tick_p99',
                                               'tick_max', 'ticks', 'expected', 'late',
                                               'rss_mb')] + [
                    fmt(s[k], '.3f') for k in ('kept', 'age_p50', 'age_p95', 'age_max',
                                               'stack_cpu', 'watts_mean', 'watts_max',
                                               'gr3d_mean')])


if __name__ == '__main__':
    main()

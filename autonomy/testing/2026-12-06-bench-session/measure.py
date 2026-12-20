"""
Score a bench recording against the #358 and #359 Bench Prep pass lines.

    python3 measure.py SESSION_DIR [--layout CSV] [--json OUT] [--skip-s S]
    python3 measure.py BAG --layout CSV

SESSION_DIR is what record.sh wrote (bag/ and layout.csv). The layout CSV
has one row per taped cone: id, x, y, colour, with x forward and y left in
metres from the floor mark under the LiDAR (base_link, which bench.launch.py
puts at the map origin), and colour blue, yellow or orange.

Prints each measured number and PASS or FAIL against its line; a line it
cannot score (no camera in the bag, say) prints SKIP. Every time is a
receive time from the recording, all on one machine. Things to know:

- The detector does not tag which scan a cone map came from. With static
  transforms it takes the newest scan it has when its timer fires, so if a
  tick takes under one scan period (the processed share says so), the scan
  behind a map is either the newest one received before the map or the one
  before that. Latency is reported between those two bounds, about 100 ms
  apart. A line passes only if the upper bound passes and fails only if the
  lower bound fails; in between it prints UNSURE. A detector that publishes
  /lhr/sensor/cones_detected/scan_received (#417) names the scan behind each
  map by its receive time, and then latency is one number, not a range. Pairing with the newest scan alone would cap the
  reading near 100 ms, so the 300 ms line could never fail.
- Latency is scan stamp to map stamp (the pass line's definition) when the
  scan stamps are on the host clock, which needs PTP to the Mid-360;
  otherwise receive to receive, which leaves out the driver's delay.
- "Ticks" are cone maps: the detector publishes one per scan it processes.
- Taped cones the detector cannot count are excluded and listed: outside
  its 0.8 to 20 m range, or inside the car box (the car's own body around
  base_link, which it drops). The box comes from vehicle.yaml through the
  detector's own car_box(); with the CAD body it is x -0.50 to 2.80 m and
  |y| under 0.80 m.
- With the plane ground model the detector publishes one ground fit record
  per scan. The report says how many scans used the fitted floor and gives
  its median roll, pitch and offset. On a still bench with a level floor
  they are near zero when the taped mount is right. They are not pass lines.
- The IMU line (#479) compares the mean gravity on /livox/imu with the
  taped mount in /tf_static. It says WARN, not FAIL, above 1 deg: its
  accuracy is not known yet. It skips the first --skip-s seconds of IMU
  samples and drops non-finite samples. It skips the line when the sensor
  was not still (spread over mean above MAX_IMU_SPREAD).
"""
import argparse
import bisect
from collections import Counter
import csv
import json
import math
import os
import statistics
import struct

from lhr_perception.camera_lidar_geometry import FUSION_DEFAULTS
from lhr_perception.lidar_cone_detector import car_box
from lhr_perception.mount_check import check_mount, DEFAULT_LIMIT_RAD
from lhr_vehicle import load_vehicle
import numpy as np
from rclpy.serialization import deserialize_message
from rosbag2_py import ConverterOptions, SequentialReader, StorageFilter, StorageOptions
from rosidl_runtime_py.utilities import get_message

CLOUD = '/lhr/lidar/points'
MAP = '/lhr/sensor/cones_detected'
SCAN = '/lhr/sensor/cones_detected/scan_received'
FUSED = '/lhr/perception/cones_fused'
STATUS = '/lhr/safety/status'
GROUND = '/lhr/perception/ground_plane'
IMU = '/livox/imu'
IMAGE = '/lhr/sensor/zed2i/left/image_rect'
INFO = '/lhr/sensor/zed2i/left/camera_info'
MAP_NS = ('cones', 'left_cones', 'right_cones')
FUSED_COLOUR = {'blue_cones': 'blue', 'yellow_cones': 'yellow', 'orange_cones': 'orange',
                'unknown_cones': None}
# The gate's detector range (gazebo_demo.launch.py), and the car box the
# detector drops (see the module docstring).
MIN_RANGE, MAX_RANGE = 0.8, 20.0
CAR_BOX = car_box(load_vehicle())
SAMPLE_HEIGHT = FUSION_DEFAULTS['sample_height_m']  # where fusion projects a cone


def stamp_ns(raw):
    sec, nsec = struct.unpack_from('<iI', raw, 4)
    return sec * 1_000_000_000 + nsec


def to_ns(stamp):
    return stamp.sec * 1_000_000_000 + stamp.nanosec


def read_bag(path, image, info):
    storage = 'mcap' if path.endswith('.mcap') else ''
    reader = SequentialReader()
    reader.open(StorageOptions(uri=path, storage_id=storage), ConverterOptions('cdr', 'cdr'))
    types = {t.name: t.type for t in reader.get_all_topics_and_types()}
    wanted = [CLOUD, MAP, SCAN, FUSED, STATUS, GROUND, IMU, image, info, '/tf_static']
    reader.set_filter(StorageFilter(topics=[t for t in wanted if t in types]))
    out = {t: [] for t in wanted}
    while reader.has_next():
        topic, raw, recv = reader.read_next()
        if topic in (CLOUD, image):  # stamps only; never deserialize the payload
            out[topic].append((recv, stamp_ns(raw)))
        else:
            out[topic].append((recv, deserialize_message(raw, get_message(types[topic]))))
    return out


def read_layout(path):
    cones = []
    with open(path, newline='') as f:
        for row in csv.DictReader(f):
            colour = (row.get('colour') or row.get('color') or '').strip().lower()
            cones.append({'id': row['id'].strip(), 'x': float(row['x']), 'y': float(row['y']),
                          'colour': colour})
    return cones


def countable(cone):
    r = math.hypot(cone['x'], cone['y'])
    if not MIN_RANGE < r < MAX_RANGE:
        return f'out of range ({r:.2f} m)'
    if CAR_BOX[0] < cone['x'] < CAR_BOX[1] and abs(cone['y']) < CAR_BOX[2]:
        return 'inside the car box'
    return ''


def closest(values, value):
    """Index of the item in sorted values nearest value."""
    i = bisect.bisect_left(values, value)
    return min((j for j in (i - 1, i) if 0 <= j < len(values)),
               key=lambda j: abs(values[j] - value))


def q(values, f):
    values = sorted(values)
    return values[min(len(values) - 1, int(f * len(values)))] if values else None


def map_cones(msg, namespaces):
    return [(m.ns, m.id, m.pose.position.x, m.pose.position.y) for m in msg.markers
            if m.action == 0 and m.ns in namespaces]


def nearest(cone, points):
    best = None
    for p in points:
        d = math.hypot(p[2] - cone['x'], p[3] - cone['y'])
        if best is None or d < best[0]:
            best = (d, p)
    return best


def quat_matrix(t):
    x, y, z, w = t.rotation.x, t.rotation.y, t.rotation.z, t.rotation.w
    m = np.eye(4)
    m[:3, :3] = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                 [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                 [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
    m[:3, 3] = [t.translation.x, t.translation.y, t.translation.z]
    return m


def frame_in_base(static, frame):
    """Return frame's pose in base_link from /tf_static, or None."""
    edges = {}
    for _, msg in static:
        for t in msg.transforms:
            edges[t.child_frame_id] = (t.header.frame_id, quat_matrix(t.transform))
    pose = np.eye(4)
    while frame != 'base_link':
        if frame not in edges:
            return None
        parent, m = edges[frame]
        pose = m @ pose
        frame = parent
    return pose


def in_view(cone, base_from_optical, info):
    p = np.linalg.inv(base_from_optical) @ [cone['x'], cone['y'], SAMPLE_HEIGHT, 1.0]
    if p[2] < 0.3:
        return False
    u = (info.p[0] * p[0] + info.p[2] * p[2]) / p[2]
    v = (info.p[5] * p[1] + info.p[6] * p[2]) / p[2]
    return 0 <= u < info.width and 0 <= v < info.height


class Report:
    def __init__(self):
        self.lines, self.numbers = [], {}

    def check(self, issue, what, value, ok):
        """Record a line: ok is True, False, None (SKIP) or a verdict string."""
        if isinstance(ok, str):
            verdict = ok
        else:
            verdict = 'SKIP' if ok is None else ('PASS' if ok else 'FAIL')
        self.lines.append((issue, what, value, verdict))

    def show(self):
        width = max(len(w) for _, w, _, _ in self.lines)
        for issue, what, value, verdict in self.lines:
            print(f'{verdict:6}  {issue:4}  {what:{width}}  {value}')


def lidar_lines(bag, cones, rep, args):
    scans = bag[CLOUD]
    maps = [(recv, msg) for recv, msg in bag[MAP] if map_cones(msg, MAP_NS)]
    # Start at the first map with a recorded scan before it. The recorder can
    # subscribe to the cloud seconds after the maps, and a map whose scan is
    # not in the bag would raise the processed share.
    t0 = max(maps[0][0], scans[0][0]) + int(args.skip_s * 1e9) if scans and maps else 0
    maps = [m for m in maps if m[0] >= t0]
    if not scans or not maps:
        rep.check('#358', 'scans and cone maps', f'{len(scans)} scans, {len(maps)} maps', False)
        return
    # From the scan behind the first map to the last map.
    first = bisect.bisect_right([s[0] for s in scans], t0) - 1
    window = [s for s in scans[max(0, first):] if s[0] <= maps[-1][0]]
    span = (scans[-1][0] - scans[0][0]) / 1e9
    rep.numbers.update(scans=len(scans), maps=len(maps), session_s=span)
    print(f'scans received {len(scans)} over {span:.1f} s; cone maps (ticks) {len(maps)}, '
          f'{len(window)} scans in their window')
    rep.check('#358', 'session at least 10 min', f'{span / 60:.1f} min', span >= 600)
    processed = len(maps) / max(1, len(window))
    rep.numbers['processed'] = processed
    rep.check('#358', 'detector handles >= 99% of scans',
              f'{processed:.1%} ({len(maps)} maps / {len(window)} scans)', processed >= 0.99)

    delay = [recv - stamp for recv, stamp in scans]
    host_clock = abs(statistics.median(delay)) < 1e9
    recvs = [s[0] for s in scans]
    tags = bag.get(SCAN, [])
    tag_recvs = [t[0] for t in tags]
    low, high = [], []
    for recv, msg in maps:
        i = bisect.bisect_right(recvs, recv) - 1
        if i < 1:
            continue
        older = i - 1
        if tags:
            # The tag is published with its map; it names the scan the recorder got nearest.
            older = i = closest(recvs, to_ns(tags[closest(tag_recvs, recv)][1].stamp))
        if host_clock:
            end = max(to_ns(m.header.stamp) for m in msg.markers if m.action == 0)
            low.append((end - scans[i][1]) / 1e6)
            high.append((end - scans[older][1]) / 1e6)
        else:
            low.append((recv - scans[i][0]) / 1e6)
            high.append((recv - scans[older][0]) / 1e6)
    how = 'scan stamp to map stamp' if host_clock else 'scan receive to map receive'
    if host_clock:
        print(f'driver delay (receive - scan stamp) p50 {q(delay, .5) / 1e6:.1f} ms, '
              f'p95 {q(delay, .95) / 1e6:.1f} ms')
    else:
        print('scan stamps are not on the host clock (no PTP): latency leaves out the '
              'driver delay')
    bounds = {name: (q(low, f), q(high, f)) for name, f in (('p50', .5), ('p95', .95))}
    bounds['max'] = (max(low), max(high))
    rep.numbers['latency_ms'] = {
        'how': how, **{k: {'low': v[0], 'high': v[1]} for k, v in bounds.items()}}
    pairing = ('from the scan each map names' if tags else
               'between the newest scan before each map and the one before it')
    print(f'scan-to-cone-map latency ({how}), {pairing}: p50 {bounds["p50"][0]:.0f} to {bounds["p50"][1]:.0f} ms')
    for name, limit in (('p95', 150), ('max', 300)):
        lo, hi = bounds[name]
        rep.check('#358', f'latency {name} <= {limit} ms', f'{lo:.0f} to {hi:.0f} ms',
                  True if hi <= limit else (False if lo > limit else 'UNSURE'))

    per_cone = {}
    for cone in cones:
        why = countable(cone)
        if why:
            print(f'cone {cone["id"]} at ({cone["x"]:.2f}, {cone["y"]:.2f}) not counted: {why}')
            continue
        hits, errors = 0, []
        for _, msg in maps:
            best = nearest(cone, map_cones(msg, MAP_NS))
            if best and best[0] <= args.match_m:
                hits += 1
                errors.append(best[0])
        rate = hits / len(maps)
        err = statistics.median(errors) if errors else None
        per_cone[cone['id']] = {'rate': rate, 'median_error_m': err}
        rep.check('#358', f'cone {cone["id"]} in >= 95% of ticks', f'{rate:.1%}', rate >= 0.95)
        rep.check('#358', f'cone {cone["id"]} median error <= 0.20 m',
                  '-' if err is None else f'{err:.3f} m', err is not None and err <= 0.20)
    rep.numbers['cones'] = per_cone

    far = {}
    for _, msg in maps:
        for ns, mid, x, y in map_cones(msg, MAP_NS):
            d = min((math.hypot(x - c['x'], y - c['y']) for c in cones), default=math.inf)
            if d > 0.5:
                far[(ns, mid)] = (x, y, d)
    for (_, mid), (x, y, d) in sorted(far.items()):
        print(f'map cone {mid} at ({x:.2f}, {y:.2f}) is {d:.2f} m from any taped cone')
    rep.numbers['far_map_cones'] = len(far)
    rep.check('#358', 'no map cone > 0.5 m from a taped one', f'{len(far)} cones', not far)

    status = bag[STATUS]
    if not status:
        rep.check('#358', 'safety_node never LIDAR_STALE', 'no status recorded', None)
        return
    live = [{v.key: v.value for v in msg.values}.get('live', '') for _, msg in status]
    stale = live.count('LIDAR_STALE')
    seen = {name: live.count(name) for name in sorted(set(live))}
    print(f'safety_node live faults over {len(live)} ticks: {seen}')
    rep.check('#358', 'safety_node never LIDAR_STALE', f'{stale} of {len(live)} ticks',
              stale == 0)


def ground_lines(bag, rep):
    """Report the detector's ground fit: which scans used it, and the floor it found."""
    records = [json.loads(msg.data) for _, msg in bag[GROUND]]
    if not records:
        print('no ground fit records: the detector ran ground_model band, '
              f'or the recording has no {GROUND}')
        return
    fitted = [r for r in records if r['reason'] == 'ok']
    rejected = Counter(r['reason'] for r in records if r['reason'] != 'ok')
    numbers = {'scans': len(records), 'fitted': len(fitted), 'rejected': dict(rejected)}
    print(f'ground fit: {len(fitted)} of {len(records)} scans on the fitted floor'
          + (f', the rest on the band {dict(rejected)}' if rejected else ''))
    if fitted:
        roll, pitch, offset = (statistics.median(r[key] for r in fitted)
                               for key in ('roll_rad', 'pitch_rad', 'offset_m'))
        numbers.update(roll_deg=math.degrees(roll), pitch_deg=math.degrees(pitch),
                       offset_m=offset)
        print(f'fitted floor, median: roll {math.degrees(roll):.2f} deg, '
              f'pitch {math.degrees(pitch):.2f} deg, offset {offset:.3f} m '
              '(near zero when the taped mount is right and the floor is level)')
    rep.numbers['ground_fit'] = numbers


# Spread over mean of the accelerometer vectors: the RMS distance from the
# mean vector, over the mean's length. Units cancel. A still Mid-360 with
# 0.01 g of noise on each axis gives about 0.017. A 0.3 g push for 0.5 s of a
# 3.5 s window gives about 0.105 and tilts the mean by about 2.45 deg. 0.05 is
# three times the still value and half the push value.
MAX_IMU_SPREAD = 0.05


def imu_lines(bag, rep, args):
    """Compare the Mid-360's gravity with the taped mount in /tf_static (#479)."""
    what = f'IMU tilt vs taped mount <= {math.degrees(DEFAULT_LIMIT_RAD):.0f} deg'
    imu = bag[IMU]
    pose = frame_in_base(bag['/tf_static'], imu[0][1].header.frame_id) if imu else None
    if pose is None:
        rep.check('#479', what, f'no {IMU} or no transform for its frame', None)
        return
    t0 = imu[0][0] + int(args.skip_s * 1e9)
    accel = np.array([(m.linear_acceleration.x, m.linear_acceleration.y,
                       m.linear_acceleration.z) for recv, m in imu if recv >= t0]).reshape(-1, 3)
    finite = accel[np.isfinite(accel).all(axis=1)]
    if len(finite) < len(accel):
        print(f'IMU: dropped {len(accel) - len(finite)} non-finite samples')
    if not len(finite):
        rep.check('#479', what, f'no finite {IMU} samples after --skip-s', None)
        return
    mean = finite.mean(axis=0)
    spread = math.sqrt(finite.var(axis=0).sum()) / max(np.linalg.norm(mean), 1e-12)
    if spread > MAX_IMU_SPREAD:
        rep.check('#479', what, f'sensor not still: spread {spread:.3f} of mean '
                  f'> {MAX_IMU_SPREAD}', None)
        return
    # Row 3 of the mount rotation is base_link up in the IMU frame.
    result = check_mount(finite, pose[2, :3])
    rep.numbers['imu_tilt'] = {key.replace('_rad', '_deg'): math.degrees(value)
                               for key, value in result._asdict().items() if key != 'ok'}
    print(f'IMU gravity: roll {math.degrees(result.roll_rad):.2f} deg, '
          f'pitch {math.degrees(result.pitch_rad):.2f} deg over {len(finite)} samples')
    rep.check('#479', what, f'{math.degrees(result.error_rad):.2f} deg',
              'PASS' if result.ok else 'WARN')


def camera_lines(bag, cones, rep, args):
    images = bag[args.image]
    if not images:
        for what in ('images >= 15 Hz', 'dropped frames < 1%', 'colours >= 90% correct',
                     'no coloured cone that is not there'):
            rep.check('#359', what, 'no camera in the recording', None)
        return
    stamps = sorted(s for _, s in images)
    gaps = np.diff(stamps) / 1e9
    period = float(np.median(gaps))
    rate = (len(stamps) - 1) / ((stamps[-1] - stamps[0]) / 1e9)
    missing = int(sum(max(0, round(g / period) - 1) for g in gaps))
    dropped = missing / (len(stamps) + missing)
    rep.numbers.update(image_hz=rate, dropped=dropped)
    rep.check('#359', 'images >= 15 Hz', f'{rate:.1f} Hz ({len(stamps)} frames)', rate >= 15)
    rep.check('#359', 'dropped frames < 1%', f'{dropped:.2%} ({missing} missing)',
              dropped < 0.01)

    fused = [msg for _, msg in bag[FUSED]]
    infos = bag[args.info]
    if not fused or not infos:
        rep.check('#359', 'colours >= 90% correct', 'no fused map or camera_info', None)
        return
    info = infos[-1][1]
    pose = frame_in_base(bag['/tf_static'], info.header.frame_id)
    if pose is None:
        print(f'no /tf_static chain from base_link to {info.header.frame_id}: '
              'every coloured cone counts as in view')
    coloured = [c for c in cones if c['colour'] in ('blue', 'yellow', 'orange')]
    view = [c for c in coloured if pose is None or in_view(c, pose, info)]
    for c in coloured:
        if c not in view:
            print(f'cone {c["id"]} is outside the camera view; not counted for colour')
    correct = 0
    for cone in view:
        best = nearest(cone, map_cones(fused[-1], FUSED_COLOUR))
        label = FUSED_COLOUR[best[1][0]] if best and best[0] <= args.match_m else None
        ok = label == cone['colour']
        correct += ok
        print(f'cone {cone["id"]} ({cone["colour"]}): fused as {label or "unknown"}'
              f'{"" if ok else "  WRONG"}')
    share = correct / len(view) if view else None
    rep.numbers['colour_correct'] = share
    rep.check('#359', 'colours >= 90% correct (final map)',
              '-' if share is None else f'{share:.0%} ({correct} of {len(view)})',
              None if share is None else share >= 0.9)
    ghosts = set()
    for msg in fused:
        for ns, mid, x, y in map_cones(msg, FUSED_COLOUR):
            if FUSED_COLOUR[ns] and min((math.hypot(x - c['x'], y - c['y']) for c in cones),
                                        default=math.inf) > 0.5:
                ghosts.add(mid)
    rep.numbers['coloured_ghosts'] = len(ghosts)
    rep.check('#359', 'no coloured cone that is not there', f'{len(ghosts)} cones', not ghosts)


def main():
    parser = argparse.ArgumentParser(description=__doc__.strip().split('\n')[0])
    parser.add_argument('session', help='record.sh folder, or a bag')
    parser.add_argument('--layout', help='default: SESSION/layout.csv')
    parser.add_argument('--json', help='write every number here')
    parser.add_argument('--skip-s', type=float, default=0.0,
                        help='ignore this long after the first cone map, '
                        'and after the first IMU sample for the IMU line')
    parser.add_argument('--match-m', type=float, default=0.5,
                        help='a map cone this close to a taped cone is that cone')
    parser.add_argument('--image', default=IMAGE)
    parser.add_argument('--info', default=INFO)
    args = parser.parse_args()
    bag_path = args.session
    if os.path.isdir(os.path.join(args.session, 'bag')):
        bag_path = os.path.join(args.session, 'bag')
    layout = args.layout or os.path.join(args.session, 'layout.csv')
    cones = read_layout(layout)
    bag = read_bag(bag_path, args.image, args.info)
    rep = Report()
    lidar_lines(bag, cones, rep, args)
    ground_lines(bag, rep)
    imu_lines(bag, rep, args)
    camera_lines(bag, cones, rep, args)
    print()
    rep.show()
    if args.json:
        with open(args.json, 'w') as f:
            json.dump({'bag': bag_path, 'layout': layout, 'lines': rep.lines,
                       **rep.numbers}, f, indent=1)


if __name__ == '__main__':
    main()

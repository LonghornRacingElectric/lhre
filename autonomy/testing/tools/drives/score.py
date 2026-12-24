"""Score the cone colors and the cone positions of our perception code on recorded drives."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

import numpy as np

from drive_data import Frames, image, labels, ros_bag

COLOURS = ('blue', 'yellow', 'orange')
DISTANCES_M = (5, 10, 15, 25)
MIN_VISIBLE_PX = 25  # cone_color_min_region_area: no smaller cone can give a region.
MAX_OCCLUSION = 0.5
OUTPUTS = ('/lhr/sensor/cones_detected', '/lhr/perception/cones_fused', '/lhr/perception/cones_classified')
MATCH_M = 0.5
OFF_COURSE_M = 3.0
SEEN_M = 15.0


def distance_bin(distance_m):
    """Return the name of the distance bin, or None past the last one."""
    low = 0
    for high in DISTANCES_M:
        if distance_m < high:
            return f'{low}-{high} m'
        low = high
    return None


def inside(region, box):
    """Return the part of the region's box that lies in the label box."""
    x, y, w, h = box
    across = min(region.x + region.width, x + w) - max(region.x, x)
    down = min(region.y + region.height, y + h) - max(region.y, y)
    return max(0, across) * max(0, down) / (region.width * region.height)


def match(regions, cones):
    """
    Return ({cone id: called color or None}, the regions on no cone).

    A region belongs to a cone when most of it lies in the cone's box. Where
    boxes overlap, the nearest cone gets it, because that one is in front. A
    cone takes the color with the most pixels of its regions.
    """
    areas, spare = {c['id']: Counter() for c in cones}, []
    near_first = sorted(cones, key=lambda c: c['distance_m'])
    for region in regions:
        owner = next((c for c in near_first if inside(region, c['box']) > 0.5), None)
        if owner:
            areas[owner['id']][region.color] += region.area
        else:
            spare.append(region)
    return {name: (max(a, key=a.get) if a else None) for name, a in areas.items()}, spare


def score_frame(regions, cones):
    """Return [(cone, 'right', 'wrong' or 'none', called color)] and the regions on no cone."""
    calls, spare = match(regions, cones)
    out = []
    for cone in cones:
        if cone['visible_px'] < MIN_VISIBLE_PX or cone['occlusion'] > MAX_OCCLUSION:
            continue
        called = calls[cone['id']]
        want = labels.COLOURS[cone['class']]
        out.append((cone, 'none' if called is None else 'right' if called == want else 'wrong', called))
    return out, spare


def classify(picture):
    """Run the color classifier of the car, its C++ core, on a BGR image, with its defaults."""
    # The only part of these tools that needs the workspace, so the import is here.
    try:
        import lhr_perception_common_core
    except ModuleNotFoundError as err:
        raise SystemExit('score.py colors runs the C++ color classifier of the car. Build autonomy/ros2, '
                         'then source its install/setup.bash in this shell.') from err
    return lhr_perception_common_core.classify_regions(picture[:, :, ::-1].copy())


def colour_rows(drive, side='left', classifier=classify, every=1):
    """Yield (frame labels, score_frame result) for the images of a drive."""
    wanted = labels.read_frames(drive)
    topic = labels.IMAGE.format(side)
    bag = ros_bag.BagReader(Path(drive) / 'bag')
    for number, (_, _, message) in enumerate(bag.messages([topic])):
        if number % every == 0:
            frame = wanted[topic, ros_bag.stamp_ns(message)]
            yield frame, score_frame(classifier(image(message)), frame['cones'])


def summarize(rows):
    """Return the counts of right, wrong and none by (color, distance bin), the wrong calls and the false regions."""
    counts, wrong, false, frames = defaultdict(Counter), Counter(), Counter(), 0
    for _, (scored, spare) in rows:
        frames += 1
        false.update(r.color for r in spare)
        for cone, result, called in scored:
            name = distance_bin(cone['distance_m'])
            if name is None:
                continue
            want = labels.COLOURS[cone['class']]
            counts[want, name][result] += 1
            if result == 'wrong':
                wrong[f'{want} called {called}'] += 1
    return {'counts': counts, 'wrong': wrong, 'false': false, 'frames': frames}


def shares(counter):
    """Return the text of one table cell: right % / wrong % (cones)."""
    total = sum(counter.values())
    if not total:
        return '-'
    return f'{100 * counter["right"] / total:.0f} / {100 * counter["wrong"] / total:.0f} ({total})'


def colour_table(results):
    """Return a Markdown table for {drive name: (light, summary)}."""
    bins = [distance_bin(d - 1e-6) for d in DISTANCES_M]
    lines = ['| Drive | Light | Color | ' + ' | '.join(bins) + ' | all | false regions per image |',
             '|---|---|---|' + '---|' * (len(bins) + 2)]
    for name, (light, s) in results.items():
        for colour in COLOURS:
            total = sum((s['counts'][colour, b] for b in bins), Counter())
            cells = [shares(s['counts'][colour, b]) for b in bins] + [shares(total)]
            lines.append(f'| {name} | {light} | {colour} | ' + ' | '.join(cells)
                         + f' | {s["false"][colour] / s["frames"]:.2f} |')
    return '\n'.join(lines)


def marker_cones(message):
    """Return the cones of a MarkerArray: xy positions in the map and the namespaces."""
    markers = [m for m in message['markers'] if m['action'] == 0]
    if any(m['header']['frame_id'] != 'map' for m in markers):
        raise ValueError('the cones are not in the map frame')
    xy = np.array([[m['pose']['position'][k] for k in 'xy'] for m in markers]).reshape(-1, 2)
    return xy, [m['ns'] for m in markers], (ros_bag.stamp_ns(markers[0]) if markers else None)


def match_positions(found, truth, limit_m=MATCH_M):
    """Pair each true cone with at most one found cone, the nearest pairs first. Return [(found, truth, metres)]."""
    if not len(found) or not len(truth):
        return []
    gaps = np.linalg.norm(found[:, None] - truth[None], axis=2)
    pairs, used_found, used_truth = [], set(), set()
    for k in np.argsort(gaps, axis=None):
        i, j = np.unravel_index(k, gaps.shape)
        if gaps[i, j] > limit_m:
            break
        if i not in used_found and j not in used_truth:
            used_found.add(i)
            used_truth.add(j)
            pairs.append((int(i), int(j), float(gaps[i, j])))
    return pairs


def seen_cones(drive):
    """Return the ids of the cones that the left camera showed well at less than SEEN_M."""
    topic = labels.IMAGE.format('left')
    return {c['id'] for (name, _), frame in labels.read_frames(drive).items() if name == topic
            for c in frame['cones'] if c['distance_m'] < SEEN_M and c['visible_px'] >= MIN_VISIBLE_PX}


def names_of(seen, truth, names, pairs):
    """Count the names that the last map gives to the seen cones, by their true color."""
    given = {j: names[i].replace('_cones', '') for i, j, _ in pairs}
    out = defaultdict(Counter)
    for j, cone in enumerate(truth):
        if cone['id'] in seen:
            out[labels.COLOURS[cone['class']]][given.get(j, 'not found')] += 1
    return {colour: dict(count) for colour, count in out.items()}


def score_cones(drive, outputs):
    """Compare the cones that the nodes published with the true ones, in the map frame."""
    drive = Path(drive)
    truth = labels.read_cones(drive)
    where = np.array([[c['x'], c['y']] for c in truth])
    seen = seen_cones(drive)
    frames = Frames(ros_bag.BagReader(drive / 'bag'))
    result = {}
    for topic, _, message in ros_bag.BagReader(outputs).messages(list(OUTPUTS)):
        xy, names, stamp = marker_cones(message)
        if stamp is None:
            continue
        out = result.setdefault(topic, {'messages': 0, 'cones': 0, 'false': 0, 'off': 0, 'gaps': [],
                                        'offsets': [], 'near': Counter()})
        out['messages'] += 1
        out['cones'] += len(xy)
        pairs = match_positions(xy, where)
        spare = xy[sorted(set(range(len(xy))) - {i for i, _, _ in pairs})]
        far = np.linalg.norm(spare[:, None] - where[None], axis=2).min(axis=1) > OFF_COURSE_M
        out['off'] += int(far.sum())
        out['false'] += int((~far).sum())
        out['gaps'] += [g for _, _, g in pairs]
        out['offsets'] += [(xy[i] - where[j]).tolist() for i, j, _ in pairs]
        out['final'] = (xy, names, pairs, stamp)
        base = frames.body([min(stamp, int(frames.times[-1]))], 'base_link')[0]
        ahead = (where - base[:2, 3]) @ base[:2, :2]
        near = (ahead[:, 0] > 1) & (np.hypot(*ahead.T) < 10) & (np.abs(np.arctan2(ahead[:, 1], ahead[:, 0])) < .7)
        got = {j for _, j, _ in pairs}
        out['near'].update('found' if j in got else 'missed' for j in np.flatnonzero(near))
    report = {}
    for topic, out in result.items():
        xy, names, pairs, _ = out['final']
        gaps = np.array(out['gaps'] or [np.nan])
        report[topic] = {
            'messages': out['messages'], 'cones_in_last': len(xy), 'matched_in_last': len(pairs),
            'false_on_course_share': round(out['false'] / max(out['cones'], 1), 4),
            'false_off_course_share': round(out['off'] / max(out['cones'], 1), 4),
            'gap_mm': {'median': round(1e3 * float(np.median(gaps))),
                       'p95': round(1e3 * float(np.percentile(gaps, 95))), 'max': round(1e3 * float(gaps.max()))},
            'mean_offset_mm': [round(1e3 * float(v)) for v in np.mean(out['offsets'] or [[np.nan] * 2], axis=0)],
            'recall_ahead_10_m': round(out['near']['found'] / max(sum(out['near'].values()), 1), 3),
            'names_of_seen_cones': names_of(seen, truth, names, pairs)}
    return report


def main(argv=None):
    """Run the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest='mode', required=True)
    colour = modes.add_parser('colors', help='run the color classifier on the images of the drives')
    colour.add_argument('drives', nargs='+', type=Path)
    colour.add_argument('--every', type=int, default=1, help='score one image in this many')
    cones = modes.add_parser('cones', help='compare the bag that replay.launch.py recorded with the true cones')
    cones.add_argument('drive', type=Path)
    cones.add_argument('outputs', type=Path)
    args = parser.parse_args(argv)
    if args.mode == 'cones':
        print(json.dumps(score_cones(args.drive, args.outputs), indent=1))
        return
    results = {d.name: (labels.read_drive(d)['light'], summarize(colour_rows(d, every=args.every)))
               for d in args.drives}
    print('Right % / wrong % (cones). The rest had no region.\n')
    print(colour_table(results))
    for name, (_, s) in results.items():
        if s['wrong']:
            print(f'\n{name}: ' + ', '.join(f'{k}: {v}' for k, v in s['wrong'].most_common()))


if __name__ == '__main__':
    main()

"""Check that the pictures, the LiDAR points and the labels of a drive agree, and draw them."""
import argparse
import json
from pathlib import Path

import cv2
import numpy as np

from drive_data import cloud_points, cone_shape, Frames, image, labels, place, project, ros_bag

COLOURS = {'blue': (255, 128, 0), 'yellow': (0, 255, 255), 'orange': (0, 110, 255)}
NEAR_M = 15.0
# The box around Orion in base_link. The car moves with the LiDAR, so its own points tell nothing about the cones.
CAR_M = ((-0.9, 2.6), (-0.95, 0.95))
CLOSE_SCALE = 4


def cone_box(cone, camera, info):
    """Return the box (left, top, right, bottom) that a cone should fill, from the poses of the bag."""
    pixels, depth = project(cone_shape(cone['class']) + [cone['x'], cone['y'], cone['z']], camera, info)
    return None if depth.min() < 0.1 else np.concatenate([pixels.min(axis=0), pixels.max(axis=0)])


def box_errors(frame, cones, camera, info):
    """Return the largest edge error in pixels of each whole, visible cone."""
    out = []
    for label in frame['cones']:
        if label['truncated'] or label['occlusion'] > 0.02 or label['distance_m'] > NEAR_M:
            continue
        want = cone_box(cones[label['id']], camera, info)
        x, y, w, h = label['box']
        # A pixel counts when its centre is on the cone, so an exact box ends up to one pixel inside the outline.
        out.append((label['id'], float(np.abs(want - [x - .5, y - .5, x + w - .5, y + h - .5]).max())))
    return out


def surface_distance(points, kind, base):
    """Return how far points are from the side of a cone."""
    spec = cone_shape(kind)
    height, radius = spec[-1, 2], spec[0, 0]
    local = points - base
    across = np.hypot(local[:, 0], local[:, 1])
    slope = np.hypot(height, radius)
    return (across * height + (local[:, 2] - height) * abs(radius)) / slope


def off_car(points, bases):
    """Return which map points are not on the car. ``bases`` has the pose of base_link at each point's time."""
    local = np.einsum('nji,nj->ni', bases[:, :3, :3], points - bases[:, :3, 3])
    return ~np.all([(local[:, k] > low) & (local[:, k] < high) for k, (low, high) in enumerate(CAR_M)], axis=0)


def smear(points, cones):
    """Return the distances from the cone sides of the points on cones, above the base slab."""
    cones = list(cones)
    bases = np.array([[c['x'], c['y'], c['z']] for c in cones])
    across = np.linalg.norm(points[:, None, :2] - bases[None, :, :2], axis=2)
    nearest = across.argmin(axis=1)
    height = points[:, 2] - bases[nearest, 2]
    close = (across.min(axis=1) < .45) & (height > .06) & (height < .5)
    out = [surface_distance(points[close & (nearest == i)], cone['class'], bases[i]) for i, cone in enumerate(cones)]
    return np.concatenate(out)


def draw(picture, frame, points, camera, info, scale=1):
    """Draw the label boxes and the LiDAR points on an image."""
    canvas = cv2.resize(picture, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
    pixels, depth = project(points, camera, info)
    seen = (depth > .3) & (pixels[:, 0] > 0) & (pixels[:, 0] < info['width']) & (pixels[:, 1] > 0) & (
        pixels[:, 1] < info['height'])
    shade = cv2.applyColorMap((np.clip(depth[seen] / 25, 0, 1) * 255).astype(np.uint8)[:, None], cv2.COLORMAP_JET)
    for (u, v), colour in zip((pixels[seen] + .5) * scale, shade[:, 0]):
        cv2.circle(canvas, (int(u), int(v)), max(1, scale), colour.tolist(), -1, cv2.LINE_AA)
    for label in frame['cones']:
        x, y, w, h = label['box']
        colour = COLOURS[labels.COLOURS[label['class']]]
        cv2.rectangle(canvas, (x * scale - 1, y * scale - 1), ((x + w) * scale, (y + h) * scale), colour, 1)
    return canvas


def close_up(canvas, label, scale, size=150):
    """Cut the part of an enlarged image around one cone."""
    x, y, w, h = label['box']
    half = size * scale // 2
    padded = cv2.copyMakeBorder(canvas, half, half, half, half, cv2.BORDER_CONSTANT)
    u, v = int((x + w / 2) * scale), int((y + h / 2) * scale)
    out = padded[v:v + 2 * half, u:u + 2 * half].copy()
    text = f"{label['class']} {label['distance_m']:.1f} m, {label['visible_px']} px"
    cv2.rectangle(out, (0, 0), (out.shape[1], 34), (255, 255, 255), -1)
    cv2.putText(out, text, (8, 24), cv2.FONT_HERSHEY_SIMPLEX, .7, (0, 0, 0), 1, cv2.LINE_AA)
    return out


def check(drive, pictures=None, count=4, side='left'):
    """Return the numbers of a drive. Draw the frame with the largest error and some others into ``pictures``."""
    drive = Path(drive)
    bag = ros_bag.BagReader(drive / 'bag')
    frames, wanted = Frames(bag), labels.read_frames(drive)
    cones = {c['id']: c for c in labels.read_cones(drive)}
    topic = labels.IMAGE.format(side)
    info = next(m for _, _, m in bag.messages([topic.replace('image_rect', 'camera_info')]))
    mount, lidar = frames.mount(info['header']['frame_id']), frames.mount('livox_frame')
    result, by_frame, by_cone = {}, {}, []
    for on in ('body', 'base_link'):
        errors = []
        for (name, ns), frame in wanted.items():
            if name == topic:
                found = box_errors(frame, cones, frames.body([ns], on)[0] @ mount, info)
                errors += [e for _, e in found]
                if on == 'body' and found:
                    by_frame[ns] = max(e for _, e in found)
                    by_cone += [(e, ns, name) for name, e in found]
        result[f'box_error_px_{on}'] = {
            'cones': len(errors), 'median': round(float(np.median(errors)), 2),
            'p95': round(float(np.percentile(errors, 95)), 2), 'max': round(max(errors), 2)}
    clouds = {'deskewed': [], 'one_pose': []}
    moved = []
    for _, _, message in bag.messages(['/lhr/lidar/points']):
        points, times = cloud_points(message)
        first = np.full(len(times), ros_bag.stamp_ns(message))
        placed = place(frames.body(times), lidar, points)
        free = off_car(placed, frames.body(times, 'base_link'))
        moved.append((int(times[0]), int(times[-1]), placed[free]))
        clouds['deskewed'].append(smear(placed[free], cones.values()))
        clouds['one_pose'].append(smear(place(frames.body(first), lidar, points)[free], cones.values()))
    for name, parts in clouds.items():
        d = np.concatenate(parts)
        result[f'lidar_to_cone_mm_{name}'] = {'points': len(d), 'mean': round(float(d.mean()) * 1e3, 1),
                                              'sd': round(float(d.std()) * 1e3, 1)}
    if pictures:
        Path(pictures).mkdir(parents=True, exist_ok=True)
        stamps = sorted(by_frame)
        chosen = {stamps[round(i)]: f'{n}' for n, i in enumerate(np.linspace(0, len(stamps) - 1, count))}
        chosen[max(by_frame, key=by_frame.get)] = 'worst'
        by_cone.sort(reverse=True)
        # The worst cone of each of six frames, then six cones from the whole range of errors.
        worst = list({ns: (ns, name) for _, ns, name in reversed(by_cone)}.values())[-6:][::-1]
        rest = [by_cone[i][1:] for i in np.linspace(6, len(by_cone) - 1, 6).astype(int)]
        tiles = dict.fromkeys(worst + rest)
        for _, _, message in bag.messages([topic]):
            ns = ros_bag.stamp_ns(message)
            wanted_here = [key for key in tiles if key[0] == ns]
            if ns in chosen or wanted_here:
                near = np.concatenate([p for a, b, p in moved if abs((a + b) // 2 - ns) <= 60_000_000])
                camera = frames.body([ns])[0] @ mount
                if wanted_here:
                    large = draw(image(message), wanted[topic, ns], near, camera, info, CLOSE_SCALE)
                    byname = {c['id']: c for c in wanted[topic, ns]['cones']}
                    for key in wanted_here:
                        tiles[key] = close_up(large, byname[key[1]], CLOSE_SCALE)
                if ns in chosen:
                    canvas = draw(image(message), wanted[topic, ns], near, camera, info)
                    cv2.imwrite(str(Path(pictures) / f'{drive.name}_{chosen[ns]}.png'), canvas)
                    cv2.imwrite(str(Path(pictures) / f'{drive.name}_{chosen[ns]}_plain.png'), image(message))
        found = [t for t in tiles.values() if t is not None]
        rows = [np.hstack(found[i:i + 4]) for i in range(0, len(found) - len(found) % 4, 4)]
        cv2.imwrite(str(Path(pictures) / f'{drive.name}_close.png'), np.vstack(rows))
        result['worst_frame_ns'] = int(max(by_frame, key=by_frame.get))
    return result


def main(argv=None):
    """Run the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('drives', nargs='+', type=Path)
    parser.add_argument('--pictures', type=Path, help='draw labelled frames into this folder')
    parser.add_argument('--count', type=int, default=4, help='frames to draw, and the worst one')
    args = parser.parse_args(argv)
    for drive in args.drives:
        print(json.dumps({'drive': drive.name, **check(drive, args.pictures, args.count)}))


if __name__ == '__main__':
    main()

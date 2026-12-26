"""Read and write the labels that lie next to the bag of a drive."""
import json
import math
from pathlib import Path

COLOURS = {'blue': 'blue', 'yellow': 'yellow', 'orange_small': 'orange', 'orange_large': 'orange'}
IMAGE = '/lhr/sensor/zed2i/{}/image_rect'
FRAME_KEYS = {'stamp_ns', 'topic', 'sun_bearing_deg', 'sun_elevation_deg', 'cones'}
CONE_KEYS = {'id', 'class', 'box', 'visible_px', 'distance_m', 'occlusion', 'truncated'}


class LabelError(ValueError):
    """A label file does not follow the format in README.md."""


def _check(ok, where, message):
    if not ok:
        raise LabelError(f'{where}: {message}')


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def check_frame(frame, where='frame'):
    """Raise LabelError unless the labels of one image are complete and in range."""
    _check(set(frame) == FRAME_KEYS, where, f'needs the keys {sorted(FRAME_KEYS)}, not {sorted(frame)}')
    _check(isinstance(frame['stamp_ns'], int) and frame['stamp_ns'] > 0, where, 'stamp_ns must be whole ns')
    _check(all(_number(frame[k]) for k in ('sun_bearing_deg', 'sun_elevation_deg')), where, 'needs the sun angles')
    seen = set()
    for cone in frame['cones']:
        name = f'{where}, cone {cone.get("id")}'
        _check(set(cone) == CONE_KEYS, name, f'needs the keys {sorted(CONE_KEYS)}, not {sorted(cone)}')
        _check(cone['id'] not in seen, name, 'is there twice')
        seen.add(cone['id'])
        _check(cone['class'] in COLOURS, name, f'has the unknown class {cone["class"]!r}')
        box = cone['box']
        _check(len(box) == 4 and all(isinstance(v, int) for v in box) and min(box) >= 0 and min(box[2:]) > 0,
               name, f'has a bad box {box}')
        _check(isinstance(cone['visible_px'], int) and 0 < cone['visible_px'] <= box[2] * box[3], name,
               f'has {cone["visible_px"]} visible pixels in a box of {box[2]} by {box[3]}')
        _check(_number(cone['distance_m']) and cone['distance_m'] > 0, name, 'needs a distance above 0 m')
        _check(_number(cone['occlusion']) and 0 <= cone['occlusion'] < 1, name, 'needs an occlusion of 0 to 1')
        _check(isinstance(cone['truncated'], bool), name, 'needs true or false for truncated')
    return frame


class LabelWriter:
    """Write labels.jsonl, one line for each image."""

    def __init__(self, path):
        """Open the file."""
        self._file = Path(path).open('w', encoding='utf-8', newline='\n')

    def write(self, frame):
        """Check and add the labels of one image."""
        self._file.write(json.dumps(check_frame(frame), separators=(',', ':')) + '\n')

    def close(self):
        """Close the file."""
        self._file.close()


def read_frames(drive):
    """Return {(topic, stamp_ns): labels} for a drive folder."""
    out = {}
    path = Path(drive) / 'labels.jsonl'
    with path.open(encoding='utf-8') as lines:
        for number, line in enumerate(lines, 1):
            frame = check_frame(json.loads(line), f'{path.name} line {number}')
            key = frame['topic'], frame['stamp_ns']
            _check(key not in out, f'{path.name} line {number}', f'repeats {key}')
            out[key] = frame
    return out


def write_cones(drive, cones):
    """Write cones.json: the class and the place of every cone in the map frame."""
    for cone in cones:
        _check(cone['class'] in COLOURS, f'cone {cone["id"]}', f'has the unknown class {cone["class"]!r}')
        _check(all(_number(cone[k]) for k in 'xyz'), f'cone {cone["id"]}', 'needs x, y and z')
    text = json.dumps({'frame_id': 'map', 'cones': cones}, indent=1)
    (Path(drive) / 'cones.json').write_text(text + '\n', encoding='utf-8', newline='\n')


def read_cones(drive):
    """Return the cones of a drive folder."""
    return json.loads((Path(drive) / 'cones.json').read_text(encoding='utf-8'))['cones']


def read_drive(drive):
    """Return drive.json: the scenario, the light and how the drive was recorded."""
    return json.loads((Path(drive) / 'drive.json').read_text(encoding='utf-8'))

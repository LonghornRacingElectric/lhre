"""camera_color_classifier's parity adapter, end to end on recorded camera frames."""

from pathlib import Path

from lhr_camera_color_classifier.parity import ClassifierAdapter, DEFAULTS, row_digests
import lhr_camera_color_classifier_core as core
from lhr_cpp import bags, parity
from lhr_perception_common_core import decode_image
import numpy as np
import pytest
from sensor_msgs.msg import Image

TOLERANCES = parity.Tolerances.from_yaml(
    Path(__file__).parents[1] / 'parity_tolerances.yaml')
# What the Python core gave on these runs before its removal (#382).
GOLDEN = Path(__file__).with_name('parity_golden.json')
TOPIC = '/lhr/sensor/zed2i/left/image_rect'
SEC = 1_000_000_000
WIDTH, HEIGHT = 160, 90
RGB = [(0, 0, 255), (255, 255, 0), (255, 100, 0), (30, 60, 200), (240, 120, 10)]


def _frame(rng, stamp_ns, encoding='bgra8', padding=0):
    """Paint cones of every color, with sensor noise, on a grey track."""
    rgb = np.clip(rng.normal(110., 20., (HEIGHT, WIDTH, 3)), 0, 255).astype(np.uint8)
    for _ in range(8):
        x, y = rng.integers(0, WIDTH), rng.integers(0, HEIGHT)
        w, h = rng.integers(2, 20), rng.integers(4, 30)
        rgb[y:y + h, x:x + w] = RGB[rng.integers(len(RGB))]
    pixels = rgb[:, :, ::-1] if encoding.startswith('b') else rgb
    if encoding.endswith('a8'):
        pixels = np.concatenate([pixels, np.full((HEIGHT, WIDTH, 1), 255, np.uint8)], axis=2)
    rows = pixels.reshape(HEIGHT, -1)
    rows = np.concatenate([rows, np.zeros((HEIGHT, padding), np.uint8)], axis=1)
    image = Image(width=WIDTH, height=HEIGHT, step=rows.shape[1], encoding=encoding)
    image.header.frame_id = 'zed2i_left_camera_optical_frame'
    image.header.stamp.sec, image.header.stamp.nanosec = divmod(stamp_ns, SEC)
    image.data = rows.tobytes()
    return image


@pytest.fixture
def bag(tmp_path):
    """Write thirty frames in every encoding, with padding and two bad frames."""
    rng = np.random.default_rng(374)
    messages = []
    for frame in range(30):
        stamp = 10 * SEC + frame * 66_000_000
        encoding = ('rgb8', 'bgr8', 'rgba8', 'bgra8')[frame % 4]
        image = _frame(rng, stamp, encoding, padding=frame % 3)
        if frame == 7:
            image.encoding = 'mono8'
        if frame == 19:
            image.data = bytes(image.data)[:-1]
        messages.append((TOPIC, image, stamp))
    path = tmp_path / 'classifier'
    bags.write_messages(path, messages)
    return path


def _run(params, bag):
    """Return the outputs of a replay with these parameters."""
    return parity.record(ClassifierAdapter(params), [bag]).outputs()


def test_a_bag_gives_the_recorded_debug_images_and_warnings(bag):
    outputs = _run({}, bag)
    assert not parity.check_golden(GOLDEN, 'bag', outputs, TOLERANCES)
    assert len(outputs) == 30
    assert [text for output in outputs for text in output['warnings']] == [
        'Unsupported image encoding: mono8', 'Image data length does not match height * step']
    # The bag has labelled regions, so the golden covers more than copied frames.
    adapter = ClassifierAdapter({})
    replay = adapter.core()
    drawn = 0
    for _, name, message, stamp in parity.replay_events(adapter, bag):
        for image in replay.feed(name, message, stamp)['published']:
            rgb = np.asarray(decode_image(message.data, message.width, message.height,
                                          message.step, message.encoding))
            drawn += image['data'] != row_digests(rgb.tobytes(), image['step'])
    assert drawn > 20


def test_overrides_reach_the_core(bag):
    params = {'min_region_area': 4, 'orange_hsv': [0, 80, 40, 25, 255, 255]}
    outputs = _run(params, bag)
    assert not parity.check_golden(GOLDEN, 'overrides', outputs, TOLERANCES)


def test_a_core_that_drifts_fails_on_the_field(bag, monkeypatch):
    class Drifted(ClassifierAdapter):
        def core(self):
            replay = super().core()
            replay.config = core.ClassifierConfig([('blue', [100, 100, 50, 130, 255, 255])], 1)
            return replay

    # A recording run must not write these outputs over the entry.
    monkeypatch.delenv(parity.RECORD_GOLDEN, raising=False)
    outputs = parity.record(Drifted({}), [bag]).outputs()
    problems = parity.check_golden(GOLDEN, 'bag', outputs, TOLERANCES)
    # Other boxes change pixels. The headers, sizes and warnings stay.
    assert {p[0].rpartition('.')[0] for p in problems} == {'published[*].data[*]'}


def test_a_row_digest_changes_with_one_byte_of_its_row():
    data = bytes(range(12))
    changed = data[:7] + b'x' + data[8:]
    before, after = row_digests(data, 4), row_digests(changed, 4)
    assert len(before) == 3 and len(set(before)) == 3
    assert [old == new for old, new in zip(before, after, strict=True)] == [True, False, True]


def test_replay_defaults_match_the_binding():
    # test_classifier_shell.cpp checks the parameters of the node against the same values.
    config = core.ClassifierConfig()
    assert DEFAULTS['min_region_area'] == config.min_region_area
    assert {name: value for name, value in DEFAULTS.items() if name != 'min_region_area'} == {
        f'{color}_hsv': list(bounds) for color, bounds in config.thresholds}


@pytest.mark.parametrize('name, value', [
    ('min_region_area', 0), ('blue_hsv', [1, 2, 3]), ('yellow_hsv', [40, 0, 0, 30, 255, 255]),
])
def test_replay_rejects_invalid_parameters(name, value):
    with pytest.raises(ValueError):
        ClassifierAdapter({name: value}).core()

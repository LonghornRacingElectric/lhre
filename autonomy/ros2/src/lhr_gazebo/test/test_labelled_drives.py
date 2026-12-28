"""
Check the tools for recorded drives (testing/tools/drives) on made-up drives.

The drives come from a PC with no ROS, so ros_bag.py has its own message
definitions and its own MCAP code. These tests compare both with ROS. They
also pin what the label checks, the scorer and the drive check call an error.
"""

import importlib.util
import math
from pathlib import Path
import sys

from launch import LaunchContext
from launch.actions import DeclareLaunchArgument
import numpy as np
import pytest
from rclpy.serialization import deserialize_message, serialize_message
import rosbag2_py
from rosidl_runtime_py.utilities import get_message
from visualization_msgs.msg import Marker, MarkerArray

TOOLS = Path(__file__).resolve().parents[4] / 'testing/tools/drives'
PACKAGE = Path(__file__).resolve().parents[1]
EPOCH = 1_798_761_600_000_000_000
OPTICAL = {'x': -.5, 'y': .5, 'z': -.5, 'w': .5}
UPRIGHT = {'x': 0., 'y': 0., 'z': 0., 'w': 1.}
WIDTH, HEIGHT, FOCAL = 640, 360, 224.
LEFT = '/lhr/sensor/zed2i/left/image_rect'
FUSED = '/lhr/perception/cones_fused'
# Sure hits of the default thresholds of cone_color.hpp, as BGR.
PAINT = {'blue': (200, 40, 20), 'yellow': (0, 220, 230), 'orange': (0, 110, 255)}


@pytest.fixture(scope='module')
def tools():
    """Load the tools as they load each other when a person runs them."""
    old = sys.path[:]
    sys.path.insert(0, str(TOOLS))
    try:
        import check
        import drive_data
        import score
    finally:
        sys.path[:] = old
    return drive_data.ros_bag, drive_data.labels, score, check, drive_data.matrix


def _vector(x=0., y=0., z=0.):
    return {'x': x, 'y': y, 'z': z}


def _transform(tools, ns, parent, child, xyz=(0., 0., 0.), rotation=None):
    return {'header': tools[0].header(ns, parent), 'child_frame_id': child,
            'transform': {'translation': _vector(*xyz), 'rotation': rotation or UPRIGHT}}


def _info(tools, ns):
    k = [FOCAL, 0., (WIDTH - 1) / 2, 0., FOCAL, (HEIGHT - 1) / 2, 0., 0., 1.]
    return {'header': tools[0].header(ns, 'optical'), 'height': HEIGHT, 'width': WIDTH,
            'distortion_model': 'plumb_bob', 'd': [0.] * 5, 'k': k,
            'r': np.eye(3).ravel().tolist(), 'p': [*k[:3], 0., *k[3:6], 0., *k[6:], 0.],
            'binning_x': 0, 'binning_y': 0,
            'roi': {'x_offset': 0, 'y_offset': 0, 'height': 0, 'width': 0, 'do_rectify': False}}


def _label(cone, box, distance, **changes):
    return {'id': cone['id'], 'class': cone['class'], 'box': box,
            'visible_px': box[2] * box[3] // 2, 'distance_m': distance,
            'occlusion': 0., 'truncated': False, **changes}


def _drive(tools, folder, cones, shift_px=0, speed=5.):
    """Write a drive: a car that goes along +x and paints each cone as a triangle."""
    ros_bag, labels, _, check, _ = tools
    folder.mkdir()
    bag = ros_bag.BagWriter(folder / 'bag')
    bag.topic('/tf_static', 'tf2_msgs/msg/TFMessage', 1, True)
    bag.topic('/tf', 'tf2_msgs/msg/TFMessage')
    bag.topic(LEFT, 'sensor_msgs/msg/Image')
    bag.topic(LEFT.replace('image_rect', 'camera_info'), 'sensor_msgs/msg/CameraInfo')
    bag.topic('/lhr/lidar/points', 'sensor_msgs/msg/PointCloud2')
    writer = labels.LabelWriter(folder / 'labels.jsonl')
    labels.write_cones(folder, cones)
    bag.write('/tf_static', {'transforms': [
        _transform(tools, EPOCH, 'base_link', 'optical', (0., 0., 1.), OPTICAL),
        _transform(tools, EPOCH, 'base_link', 'livox_frame', (0., 0., 1.))]}, EPOCH)
    for step in range(11):
        ns = EPOCH + step * 20_000_000
        x = speed * step * .02
        bag.write('/tf', {'transforms': [
            _transform(tools, ns, 'map', 'base_link', (x, 0., 0.)),
            _transform(tools, ns, 'base_link', 'body')]}, ns)
        if step % 5:
            continue
        info = _info(tools, ns)
        camera = np.eye(4)
        camera[:3, :3] = tools[4](OPTICAL)
        camera[:3, 3] = x, 0., 1.
        picture, found = np.full((HEIGHT, WIDTH, 4), 128, np.uint8), []
        for cone in cones:
            left, top, right, bottom = check.cone_box(cone, camera, info)
            box = [math.ceil(left) + shift_px, math.ceil(top)]
            box += [math.floor(right) + shift_px - box[0] + 1, math.floor(bottom) - box[1] + 1]
            picture[box[1]:box[1] + box[3], box[0]:box[0] + box[2], :3] = PAINT[
                labels.COLOURS[cone['class']]]
            found.append(_label(cone, box, cone['x'] - x))
        bag.write(LEFT, {'header': info['header'], 'height': HEIGHT, 'width': WIDTH,
                         'encoding': 'bgra8', 'is_bigendian': 0, 'step': 4 * WIDTH,
                         'data': picture.tobytes()}, ns)
        bag.write(LEFT.replace('image_rect', 'camera_info'), info, ns)
        writer.write({'stamp_ns': ns, 'topic': LEFT, 'sun_bearing_deg': 180.,
                      'sun_elevation_deg': 60., 'cones': found})
        if step < 10:
            _cloud(tools, bag, ns, cones, x, speed)
    writer.close()
    bag.close()
    return folder


def _cloud(tools, bag, ns, cones, x, speed):
    """Write points on the side of each cone. Each has its own time and LiDAR position."""
    point = np.dtype({'names': ['x', 'y', 'z', 'timestamp'], 'formats': ['<f4'] * 3 + ['<f8'],
                      'offsets': [0, 4, 8, 12], 'itemsize': 20})
    out = np.zeros(40 * len(cones) + 1, point)
    out['timestamp'] = ns + np.linspace(0, 90e6, len(out))
    for i, cone in enumerate(cones):
        shape = tools[3].cone_shape(cone['class'])
        height, radius = shape[-1, 2], abs(shape[0, 0])
        for j in range(40):
            row = out[40 * i + j]
            z = .1 + .1 * j / 40
            seconds = (row['timestamp'] - ns) * 1e-9
            row['x'] = cone['x'] - radius * (1 - z / height) - x - speed * seconds
            row['y'], row['z'] = cone['y'], z - 1.
    fields = [{'name': n, 'offset': o, 'datatype': d, 'count': 1}
              for n, o, d in (('x', 0, 7), ('y', 4, 7), ('z', 8, 7), ('timestamp', 12, 8))]
    bag.write('/lhr/lidar/points', {
        'header': tools[0].header(ns, 'livox_frame'), 'height': 1, 'width': len(out),
        'fields': fields, 'is_bigendian': False, 'point_step': 20, 'row_step': 20 * len(out),
        'data': out.tobytes(), 'is_dense': True}, ns)


CONES = [{'id': 0, 'class': 'blue', 'x': 4., 'y': 1., 'z': 0.},
         {'id': 1, 'class': 'yellow', 'x': 4., 'y': -1., 'z': 0.},
         {'id': 2, 'class': 'orange_large', 'x': 7., 'y': .2, 'z': 0.}]


@pytest.fixture(scope='module')
def drive(tools, tmp_path_factory):
    return _drive(tools, tmp_path_factory.mktemp('drives') / 'good', CONES)


def _sample(codec, name, seed):
    """Return a message with a different value in every field."""
    kinds = codec.types
    out = {}
    for k, (field, base, array) in enumerate(kinds[name]):
        def one(offset, base=base, k=k):
            value = (seed * 7 + k * 3 + offset) % 100 + 1
            if base == 'string':
                return f's{value}'
            if base == 'bool':
                return bool(value % 2)
            if base in kinds:
                return _sample(codec, base, value)
            return value + .5 if base.startswith('float') else value
        size = 0 if array is None else int(array) if array.isdigit() else 3
        out[field] = one(0) if array is None else [one(i) for i in range(size)]
    return out


def _same(message, want):
    for field, value in want.items():
        have = getattr(message, field)
        if isinstance(value, dict):
            _same(have, value)
        elif isinstance(value, list) and value and isinstance(value[0], dict):
            assert len(have) == len(value)
            for a, b in zip(have, value):
                _same(a, b)
        else:
            assert (list(have) if isinstance(value, list) else have) == value, field


TYPES = ['sensor_msgs/msg/Image', 'sensor_msgs/msg/CameraInfo', 'sensor_msgs/msg/PointCloud2',
         'sensor_msgs/msg/Imu', 'sensor_msgs/msg/JointState', 'nav_msgs/msg/Odometry',
         'tf2_msgs/msg/TFMessage']


def test_rosbag2_reads_every_type_and_field_that_the_recorder_writes(tools, tmp_path):
    ros_bag = tools[0]
    bag, sent = ros_bag.BagWriter(tmp_path / 'bag'), []
    for k, name in enumerate(TYPES):
        bag.topic(f'/t{k}', name, latched=k == 0)
        codec = ros_bag.Codec(name, ros_bag.definition(name))
        sent.append(_sample(codec, codec.root, k))
    for k, message in enumerate(sent):
        bag.write(f'/t{k}', message, EPOCH + k)
    bag.close()
    reader = rosbag2_py.SequentialReader()
    reader.open(rosbag2_py.StorageOptions(uri=str(tmp_path / 'bag'), storage_id=''),
                rosbag2_py.ConverterOptions('cdr', 'cdr'))
    assert {t.name: t.type for t in reader.get_all_topics_and_types()} == {
        f'/t{k}': name for k, name in enumerate(TYPES)}
    for k, message in enumerate(sent):
        topic, raw, received = reader.read_next()
        assert (topic, received) == (f'/t{k}', EPOCH + k)
        _same(deserialize_message(raw, get_message(TYPES[k])), message)
    assert not reader.has_next()


def test_the_reader_reads_a_marker_bag_of_rosbag2(tools, tmp_path):
    marker = Marker(ns='blue_cones', id=4)
    marker.header.frame_id = 'map'
    marker.header.stamp.sec, marker.header.stamp.nanosec = 12, 34
    marker.pose.position.x, marker.pose.position.y = 3.5, -2.25
    writer = rosbag2_py.SequentialWriter()
    writer.open(rosbag2_py.StorageOptions(uri=str(tmp_path / 'bag'), storage_id='mcap'),
                rosbag2_py.ConverterOptions('cdr', 'cdr'))
    writer.create_topic(rosbag2_py.TopicMetadata(
        id=0, name=FUSED, type='visualization_msgs/msg/MarkerArray', serialization_format='cdr'))
    cleared = Marker(action=Marker.DELETEALL)
    writer.write(FUSED, serialize_message(MarkerArray(markers=[cleared, marker])), 99)
    del writer
    (topic, received, message), = tools[0].BagReader(tmp_path / 'bag').messages([FUSED])
    assert (topic, received) == (FUSED, 99)
    xy, names, stamp = tools[2].marker_cones(message)
    assert (xy.tolist(), names, stamp) == ([[3.5, -2.25]], ['blue_cones'], 12_000_000_034)


def test_a_bag_refuses_messages_out_of_time_order(tools, tmp_path):
    bag = tools[0].BagWriter(tmp_path / 'bag')
    bag.topic('/tf', 'tf2_msgs/msg/TFMessage')
    bag.write('/tf', {'transforms': []}, 10)
    with pytest.raises(ValueError, match='older'):
        bag.write('/tf', {'transforms': []}, 9)
    bag.close()


@pytest.mark.parametrize('change, message', [
    ({'class': 'green'}, 'unknown class'), ({'box': [1, 2, 0, 4]}, 'bad box'),
    ({'box': [1., 2, 3, 4]}, 'bad box'), ({'visible_px': 101}, 'visible pixels'),
    ({'visible_px': 0}, 'visible pixels'), ({'occlusion': 1.}, 'occlusion'),
    ({'distance_m': float('nan')}, 'distance'), ({'truncated': 0}, 'truncated')])
def test_a_label_out_of_range_is_refused(tools, change, message):
    labels = tools[1]
    good = _label(CONES[0], [5, 5, 10, 10], 3.)
    frame = {'stamp_ns': EPOCH, 'topic': LEFT, 'sun_bearing_deg': 0., 'sun_elevation_deg': 9.,
             'cones': [good]}
    labels.check_frame(frame)
    with pytest.raises(labels.LabelError, match=message):
        labels.check_frame({**frame, 'cones': [{**good, **change}]})
    with pytest.raises(labels.LabelError, match='twice'):
        labels.check_frame({**frame, 'cones': [good, good]})


def test_the_check_passes_a_good_drive(tools, drive, tmp_path):
    found = tools[3].check(drive, tmp_path / 'pictures', count=2)
    assert found['box_error_px_body']['cones'] == 9
    assert found['box_error_px_body']['max'] < 1.
    assert abs(found['lidar_to_cone_mm_deskewed']['mean']) < 1.
    assert found['lidar_to_cone_mm_deskewed']['sd'] < 1.
    assert found['lidar_to_cone_mm_one_pose']['mean'] > 50.
    assert (tmp_path / 'pictures' / 'good_worst.png').is_file()


def test_the_check_finds_boxes_that_miss_their_cones(tools, tmp_path):
    shifted = _drive(tools, tmp_path / 'shifted', CONES, shift_px=4)
    assert tools[3].check(shifted)['box_error_px_body']['median'] > 3.


def test_a_point_counts_only_for_its_nearest_cone(tools):
    check = tools[3]
    cones = [{'class': 'blue', 'x': 5., 'y': y, 'z': 0.} for y in (0., .4)]
    height, radius = check.cone_shape('blue')[-1, 2], check.cone_shape('blue')[0, 0]
    points = np.array([[5. - abs(radius) / 2, c['y'], height / 2] for c in cones])
    assert np.allclose(check.smear(points, cones), 0., atol=1e-9)
    assert len(check.smear(points + [0., 5., 0.], cones)) == 0


def test_the_real_classifier_scores_a_clean_drive_as_all_right(tools, drive):
    score = tools[2]
    result = score.summarize(score.colour_rows(drive))
    assert result['frames'] == 3
    assert result['counts']['blue', '0-5 m'] == {'right': 3}
    assert result['counts']['orange', '5-10 m'] == {'right': 3}
    assert not result['wrong'] and not result['false']
    table = score.colour_table({'good': ('noon', result)})
    assert '| good | noon | yellow | 100 / 0 (3) | - |' in table


def test_colors_without_the_workspace_says_what_to_source(tools, drive, monkeypatch):
    monkeypatch.setitem(sys.modules, 'lhr_perception_common_core', None)
    with pytest.raises(SystemExit, match='Build autonomy/ros2, then source its install/setup'):
        list(tools[2].colour_rows(drive))


class _Region:
    def __init__(self, color, x, y, width, height, area=None):
        self.color, self.x, self.y = color, x, y
        self.width, self.height, self.area = width, height, area or width * height


def test_wrong_none_and_false_regions_are_counted_apart(tools):
    cones = [_label(CONES[0], [10, 10, 20, 20], 3.), _label(CONES[1], [50, 10, 20, 20], 3.),
             _label(CONES[2], [90, 10, 20, 20], 3.)]
    regions = [_Region('blue', 12, 12, 8, 4), _Region('orange', 12, 20, 10, 8),
               _Region('yellow', 55, 12, 8, 8), _Region('blue', 200, 5, 9, 9)]
    scored, spare = tools[2].score_frame(regions, cones)
    assert [(c['id'], result, called) for c, result, called in scored] == [
        (0, 'wrong', 'orange'), (1, 'right', 'yellow'), (2, 'none', None)]
    assert spare == regions[3:]


def test_a_large_region_behind_a_cone_is_not_a_hit(tools):
    cone = _label(CONES[1], [50, 10, 20, 20], 3.)
    scored, spare = tools[2].score_frame([_Region('yellow', 0, 0, 300, 60)], [cone])
    assert scored[0][1] == 'none' and len(spare) == 1


def test_the_front_cone_gets_the_region_and_a_hidden_cone_does_not_count(tools):
    front = _label(CONES[0], [10, 10, 20, 20], 3.)
    back = _label(CONES[1], [12, 8, 16, 16], 8., occlusion=.8)
    scored, _ = tools[2].score_frame([_Region('blue', 13, 12, 10, 10)], [back, front])
    assert [(c['id'], r) for c, r, _ in scored] == [(0, 'right')]
    small = {**front, 'visible_px': 24}
    assert tools[2].score_frame([], [small])[0] == []


def test_each_true_cone_takes_one_found_cone_the_nearest(tools):
    found = np.array([[1.3, 0.], [1.1, 0.], [9., 9.]])
    truth = np.array([[1., 0.], [5., 0.]])
    (pair,) = tools[2].match_positions(found, truth)
    assert pair[:2] == (1, 0) and pair[2] == pytest.approx(.1)
    assert tools[2].match_positions(np.zeros((0, 2)), truth) == []


def test_found_cones_are_scored_against_the_true_map(tools, drive, monkeypatch):
    score = tools[2]

    def marker(ns, x, y, action=0):
        return {'header': tools[0].header(EPOCH + 100_000_000, 'map'), 'ns': ns, 'action': action,
                'pose': {'position': _vector(x, y)}}
    message = {'markers': [marker('', 0., 0., 3), marker('blue_cones', 4.03, 1.),
                           marker('unknown_cones', 7.03, .2), marker('yellow_cones', 20., 20.)]}

    class Outputs:
        def __init__(self, path):
            self.real = path != 'outputs' and tools[0].BagReader(path)

        def messages(self, topics):
            return self.real.messages(topics) if self.real else [(FUSED, 0, message)]
    monkeypatch.setattr(score, 'ros_bag', type('Bag', (), {
        'BagReader': Outputs, 'stamp_ns': staticmethod(tools[0].stamp_ns)}))
    result = score.score_cones(drive, 'outputs')[FUSED]
    assert result['matched_in_last'] == 2
    assert result['false_off_course_share'] == pytest.approx(1 / 3, abs=1e-3)
    assert result['false_on_course_share'] == 0
    assert result['mean_offset_mm'] == [30, 0]
    assert result['recall_ahead_10_m'] == pytest.approx(2 / 3, abs=1e-3)
    assert result['names_of_seen_cones'] == {
        'blue': {'blue': 1}, 'yellow': {'not found': 1}, 'orange': {'unknown': 1}}
    message['markers'][3] = marker('yellow_cones', 4., -2.)
    assert score.score_cones(drive, 'outputs')[FUSED]['false_on_course_share'] > .3
    message['markers'][1]['header']['frame_id'] = 'base_link'
    with pytest.raises(ValueError, match='map frame'):
        score.score_cones(drive, 'outputs')


def _launch_file(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_replay_runs_the_default_nodes_of_the_gate(monkeypatch):
    replay = _launch_file(TOOLS / 'replay.launch.py', 'drive_replay')
    monkeypatch.setattr(replay, 'get_package_share_directory', lambda _: str(PACKAGE))
    context = LaunchContext()
    for action in replay.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument) and action.default_value:
            action.execute(context)
    nodes = {n._Node__node_name: n for n in replay.perception_nodes(context)}
    assert sorted(nodes) == sorted(replay.NODES)
    assert nodes['camera_lidar_fusion']._Node__package == 'lhr_camera_lidar_fusion'
    assert nodes['lidar_cone_detector']._Node__package == 'lhr_lidar_cone_detector'
    assert context.launch_configurations['lidar_sensor_transform_source'] == 'tf'

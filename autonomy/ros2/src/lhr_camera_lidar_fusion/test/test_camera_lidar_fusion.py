"""
Exercise the fusion core using real ROS messages and timestamped TF.

FusionReplay gives the core what the node gives it. test_fusion_shell.cpp has
the cases for the node: topics, QoS, parameters, clock, log text and timer.
"""

from copy import deepcopy

from builtin_interfaces.msg import Time
from geometry_msgs.msg import TransformStamped
from lhr_camera_lidar_fusion.parity import FusionReplay
import numpy as np
import pytest
from sensor_msgs.msg import CameraInfo, Image
from visualization_msgs.msg import Marker, MarkerArray

SEC = 1_000_000_000


@pytest.fixture
def node():
    """Build the core with the default parameters, a new TF buffer and the time at 0."""
    return FusionReplay()


def snapshot(stamp=10, namespace='left_cones', x=0., cone_id=7):
    """Build a planar map; its displayed side must not become a camera color."""
    marker = Marker()
    marker.id, marker.ns = cone_id, namespace
    marker.header.frame_id, marker.header.stamp.sec = 'map', stamp
    marker.type = Marker.SPHERE
    marker.pose.position.x, marker.pose.position.z = x, 5.
    marker.pose.orientation.w = 1.
    marker.scale.x = marker.scale.y = marker.scale.z = .35
    return MarkerArray(markers=[marker])


def camera_pair(stamp=10, color=(0, 0, 255)):
    """Provide the ideal left calibration and a colored patch at the center."""
    info = CameraInfo(width=100, height=80)
    info.header.frame_id, info.header.stamp.sec = 'camera_optical', stamp
    info.p = [100., 0., 50., 0., 0., 100., 40., 0., 0., 0., 1., 0.]
    info.r = [1., 0., 0., 0., 1., 0., 0., 0., 1.]
    info.d = [0.] * 5
    image = Image(width=100, height=80, step=300, encoding='rgb8')
    image.header = deepcopy(info.header)
    rgb = np.zeros((80, 100, 3), dtype=np.uint8)
    rgb[35:51, 45:56] = color
    image.data = rgb.tobytes()
    return image, info


def insert_tf(node, stamp=10, x=0., static=False):
    """Supply a map-to-optical transform; no latest-TF substitute is needed."""
    transform = TransformStamped()
    transform.header.frame_id, transform.child_frame_id = 'camera_optical', 'map'
    transform.header.stamp.sec = stamp
    transform.transform.rotation.w = 1.
    transform.transform.translation.x = x
    if static:
        node.tf_buffer.set_transform_static(transform, 'test')
    else:
        node.tf_buffer.set_transform(transform, 'test')


def observe(node, stamp, color=(0, 0, 255), tf=True):
    """Feed one independent image and run one fusion tick."""
    node.on_map(snapshot(stamp))
    image, info = camera_pair(stamp, color)
    node.on_info(info)
    node.on_image(image)
    if tf:
        insert_tf(node, stamp)
    node.process()


def test_map_without_camera_is_unknown_and_positions_and_ids_are_preserved(node):
    """Inferred display namespaces are never used as measured colors."""
    original = snapshot()
    node.on_map(original)
    output = node.output_snapshot()
    assert len(output.markers) == 1
    marker = output.markers[0]
    assert (marker.id, marker.ns) == (7, 'unknown_cones')
    assert marker.pose == original.markers[0].pose
    assert marker.header == original.markers[0].header
    assert marker.scale == original.markers[0].scale
    assert original.markers[0].ns == 'left_cones'


def test_colors_confirm_from_three_distinct_images_and_missing_camera_keeps_map(node):
    """The map is always available, with measured colors only after confirmation."""
    for stamp in (10, 11, 12):
        observe(node, stamp)
    assert node.output_snapshot().markers[0].ns == 'blue_cones'
    image, info = camera_pair(12, (255, 255, 0))
    node.on_info(info)
    node.on_image(image)
    node.process()
    assert node.output_snapshot().markers[0].ns == 'blue_cones'
    node.on_map(snapshot(13))
    assert node.output_snapshot().markers[0].ns == 'blue_cones'


def test_pending_image_retries_tf_but_never_uses_latest_pose(node):
    """A transform at a different timestamp must not color a cone."""
    observe(node, 10, tf=False)
    assert node.core.processed_stamp == 0
    insert_tf(node, 11, x=10.)
    node.process()
    assert node.core.processed_stamp == 0
    insert_tf(node, 10)
    node.process()
    assert node.core.processed_stamp == 10_000_000_000


@pytest.mark.parametrize('change', ['stamp', 'frame', 'size', 'distortion', 'crop'])
def test_incompatible_camera_info_never_votes(node, change):
    """Same-time, same-frame, same-size rectified calibration is required."""
    node.on_map(snapshot())
    image, info = camera_pair()
    if change == 'stamp':
        info.header.stamp.sec = 9
    elif change == 'frame':
        info.header.frame_id = 'other_camera'
    elif change == 'size':
        info.width = 99
    elif change == 'distortion':
        info.d = [.1, 0., 0., 0., 0.]
    else:
        info.roi.x_offset = 1
    insert_tf(node)
    node.on_info(info)
    node.on_image(image)
    node.process()
    assert node.core.evidence.labels() == {7: None}
    assert node.core.processed_stamp == 0


def test_future_or_stale_map_cannot_color_current_image(node):
    """A map must predate the image and be inside the configured age gate."""
    node.on_map(snapshot(11))
    image, info = camera_pair(10)
    insert_tf(node, 10)
    node.on_info(info)
    node.on_image(image)
    node.process()
    assert node.core.processed_stamp == 0
    node.on_map(snapshot(12))
    image, info = camera_pair(13)
    insert_tf(node, 13)
    node.on_info(info)
    node.on_image(image)
    node.process()
    assert node.core.processed_stamp == 0


def test_namespace_transitions_and_removal_do_not_leave_duplicate_markers(node):
    """Source display transitions keep identity; output transitions delete old keys."""
    node.on_map(snapshot())
    node.publish_map()
    moved = snapshot(11, 'right_cones')
    deletion = deepcopy(moved.markers[0])
    deletion.ns, deletion.action = 'left_cones', Marker.DELETE
    moved.markers.insert(0, deletion)
    node.on_map(moved)
    assert node.core.evidence.labels() == {7: None}
    for stamp in (12, 13, 14):
        observe(node, stamp)
    node.core.published_keys = {('unknown_cones', 7)}
    output = node.output_snapshot()
    assert [(m.ns, m.id, m.action) for m in output.markers] == [
        ('unknown_cones', 7, Marker.DELETE), ('blue_cones', 7, Marker.ADD)]
    node.on_map(MarkerArray())
    assert not node.current_map
    assert node.core.evidence.labels() == {}


def test_malformed_snapshots_are_rejected_atomically(node):
    """Duplicate IDs and mixed frames/times cannot partially replace the map."""
    node.on_map(snapshot())
    for change in ('id', 'frame', 'stamp'):
        first = snapshot(11).markers[0]
        second = deepcopy(first)
        second.id = 8
        if change == 'id':
            second.id, second.pose.position.x = 7, 2.
        elif change == 'frame':
            second.header.frame_id = 'base_link'
        else:
            second.header.stamp.sec = 12
        node.on_map(MarkerArray(markers=[first, second]))
        assert list(node.current_map) == [7]
        assert node.core.last_map_stamp == 10_000_000_000


NAN, INF = float('nan'), float('inf')


def cones(positions, stamp=11):
    """Return a snapshot with one marker per (id, x) or (id, axis, value)."""
    markers = []
    for cone_id, *place in positions:
        marker = snapshot(stamp, cone_id=cone_id).markers[0]
        axis, value = place if len(place) == 2 else ('x', place[0])
        setattr(marker.pose.position, axis, value)
        markers.append(marker)
    return MarkerArray(markers=markers)


def published(node, output):
    """Return the messages of one output since the last clear, 'fused' or 'classified'."""
    return [message for name, message in node.published if name == output]


def forget_outputs(node):
    """Start a new record of the output messages and the warnings."""
    node.published.clear()
    node.warnings.clear()


def added(message):
    """Return the IDs of the cones that a message adds."""
    return [m.id for m in message.markers if m.action == Marker.ADD]


@pytest.mark.parametrize('axis', ['x', 'y', 'z'])
@pytest.mark.parametrize('value', [NAN, INF, -INF])
def test_one_non_finite_cone_does_not_stop_the_classified_topic(node, axis, value):
    """The other cones still publish, and with their colors (#564)."""
    for stamp in (10, 11, 12):
        observe(node, stamp)
    forget_outputs(node)
    node.on_map(cones([(7, 0.), (8, axis, value), (9, 3.)], stamp=13))
    assert added(published(node, 'classified')[-1]) == [7, 9]
    assert node.core.last_map_stamp == 13_000_000_000
    assert node.core.evidence.labels() == {7: 'blue', 9: None}
    assert node.warnings == ['Dropped 1 cones with a NaN or an infinite position.']
    # The cone comes back with its next finite position.
    node.on_map(cones([(7, 0.), (8, 1.), (9, 3.)], stamp=14))
    assert added(published(node, 'classified')[-1]) == [7, 8, 9]
    assert len(node.warnings) == 1


def test_a_dropped_cone_loses_its_color_votes(node):
    """As a cone that a snapshot removes does. New images must confirm it again."""
    for stamp in (10, 11, 12):
        observe(node, stamp)
    assert node.core.evidence.labels() == {7: 'blue'}
    node.on_map(cones([(7, NAN), (9, 3.)], stamp=13))
    node.on_map(cones([(7, 0.), (9, 3.)], stamp=14))
    assert node.core.evidence.labels() == {7: None, 9: None}


@pytest.mark.parametrize('order', [slice(None), slice(None, None, -1)])
def test_a_non_finite_repeat_of_an_id_keeps_its_finite_position(node, order):
    """As in the track builder (#555), in either marker order."""
    node.on_map(cones([(7, 2.), (7, NAN)][order]))
    assert list(node.current_map) == [7]
    assert node.core.map_history()[-1][1] == {7: (2., 0., 5.)}
    position = node.current_map[7].pose.position
    assert (position.x, position.y, position.z) == (2., 0., 5.)


def test_a_snapshot_with_no_finite_cone_keeps_the_last_map(node):
    """Nothing says where the cones are, so it is not an empty map."""
    for stamp in (10, 11, 12):
        observe(node, stamp)
    forget_outputs(node)
    node.on_map(cones([(7, NAN), (8, INF)], stamp=13))
    assert node.published == []
    assert list(node.current_map) == [7]
    assert node.core.evidence.labels() == {7: 'blue'}
    # The map's stamp stands still, which is what PERCEPTION_STALE reads.
    assert node.core.last_map_stamp == 12_000_000_000
    assert node.warnings == ['Dropped 2 cones with a NaN or an infinite position.']


def test_a_non_finite_cone_does_not_hide_a_malformed_snapshot(node):
    """A frame, stamp or ID error still rejects the whole snapshot."""
    node.on_map(snapshot())
    wrong_frame = cones([(7, 0.), (8, NAN)])
    wrong_frame.markers[1].header.frame_id = 'base_link'
    for bad in (wrong_frame, cones([(9, NAN), (7, 0.), (7, 2.)])):
        node.on_map(bad)
        assert list(node.current_map) == [7]
        assert node.core.last_map_stamp == 10_000_000_000


def test_zero_stamp_bad_image_and_replay_restart_do_not_reuse_evidence(node):
    """A replay reset discards previous colors, maps, and pending images."""
    for stamp in (10, 11, 12):
        observe(node, stamp)
    image, info = camera_pair(0)
    node.on_info(info)
    node.on_image(image)
    node.process()
    assert node.core.evidence.labels() == {7: 'blue'}
    image, info = camera_pair(13)
    image.encoding = 'mono8'
    node.on_info(info)
    node.on_image(image)
    node.process()
    assert node.core.evidence.labels() == {7: 'blue'}
    node.on_map(snapshot(1))
    assert node.core.evidence.labels() == {7: None}
    assert len(node.core.map_history()) == 1
    assert node.core.map_history()[0][0] == 1_000_000_000


@pytest.mark.parametrize('seconds,nanoseconds', [(11, 900_000_000), (1, 0), (12, 0)])
def test_late_or_duplicate_image_preserves_map_votes_tf_and_orange(node, seconds, nanoseconds):
    """A delayed frame must not erase the map, physical color memory, or TF."""
    for stamp in (10, 11, 12):
        observe(node, stamp, color=(255, 100, 0))
    original = deepcopy(node.current_map)
    history = node.core.map_history()
    image, _ = camera_pair(seconds)
    image.header.stamp.nanosec = nanoseconds
    node.on_image(image)
    assert node.current_map == original
    assert node.core.evidence.labels() == {7: 'orange'}
    assert node.core.map_history() == history
    assert node.core.last_image_stamp == node.core.processed_stamp == 12_000_000_000
    assert not node.core.images()
    assert node.tf_buffer.can_transform_core('camera_optical', 'map', Time(sec=12))[0]
    assert node.core.classified_keys == {('left_cones', 7)}
    assert node.output_snapshot().markers[-1].ns == 'orange_cones'
    # The next valid frame continues the same map and color evidence.
    observe(node, 13, color=(255, 100, 0))
    assert node.core.processed_stamp == 13_000_000_000
    assert node.core.evidence.labels() == {7: 'orange'}


def test_histories_are_bounded_even_when_tf_is_missing(node):
    """Fast publishers cannot build an unbounded queue while TF is absent."""
    for i in range(100):
        image, info = camera_pair(10)
        image.header.stamp.nanosec = info.header.stamp.nanosec = i
        node.on_image(image)
        node.on_info(info)
        msg = snapshot(10)
        msg.markers[0].header.stamp.nanosec = i
        node.on_map(msg)
    assert len(node.core.images()) <= 60
    assert len(node.core.infos()) <= 60
    assert len(node.core.map_history()) <= 30


def test_late_subscriber_receives_complete_colored_map(node):
    """
    The last message alone gives a new viewer the full map.

    ALateViewerGetsTheWholeMapFromOneMessage in test_fusion_shell.cpp subscribes late.
    """
    for stamp in (10, 11, 12):
        observe(node, stamp)
    latest = published(node, 'fused')[-1]
    adds = [m for m in latest.markers if m.action == m.ADD]
    assert [(m.id, m.ns) for m in adds] == [(7, 'blue_cones')]


@pytest.mark.parametrize('reset_kind', ['map', 'clock'])
def test_reset_discards_previous_epoch_dynamic_tf_and_keeps_static_mount(node, reset_kind):
    """Reused timestamps must wait for the new pose, while rigid mounts survive."""
    mount = TransformStamped()
    mount.header.frame_id, mount.child_frame_id = 'camera_optical', 'rigid_mount'
    mount.transform.rotation.w = 1.
    node.tf_buffer.set_transform_static(mount, 'test')
    insert_tf(node, 10)
    observe(node, 11)
    node.now_ns = 11 * SEC
    node.process()
    if reset_kind == 'map':
        node.on_map(snapshot(10))
    else:
        # This TF buffer has no clock, so only the core's reset can clear it.
        node.now_ns = 10_900_000_000
        node.process()
    node.on_map(snapshot(10))
    image, info = camera_pair(10)
    node.on_info(info)
    node.on_image(image)
    node.process()
    assert node.core.processed_stamp == 0
    assert node.tf_buffer.can_transform_core('camera_optical', 'rigid_mount', Time())[0]
    insert_tf(node, 10)
    node.process()
    assert node.core.processed_stamp == 10_000_000_000


def test_deleteall_clears_map_pending_inputs_and_votes(node):
    """An upstream map reset cannot leave an old latched colored map."""
    observe(node, 10)
    reset = Marker(action=Marker.DELETEALL)
    node.on_map(MarkerArray(markers=[reset]))
    assert not node.current_map
    assert not node.core.images() and not node.core.infos() and not node.core.map_history()
    assert node.core.evidence.labels() == {}


def test_classified_map_uses_lidar_sides_before_camera_confirmation(node):
    """An absent camera must leave inferred sides available without fabricating color."""
    original = snapshot(namespace='right_cones')
    node.on_map(original)
    marker = node.output_snapshot(classified=True).markers[0]
    assert marker.ns == 'right_cones'
    assert marker.id == 7
    assert marker.pose == original.markers[0].pose
    assert marker.header == original.markers[0].header
    assert node.output_snapshot().markers[0].ns == 'unknown_cones'
    node.on_map(snapshot(11, namespace='cones'))
    assert node.output_snapshot(classified=True).markers[-1].ns == 'cones'


def test_camera_overrides_opposite_lidar_side_then_timer_expires_it(node):
    """Camera loss returns to the current LiDAR side without waiting for a new map."""
    for stamp in (10, 11, 12):
        observe(node, stamp)
    node.now_ns = 12 * SEC
    node.on_map(snapshot(12, namespace='right_cones'))
    assert node.output_snapshot(classified=True).markers[-1].ns == 'left_cones'
    assert node.core.classified_keys == {('left_cones', 7)}
    node.now_ns = 12_600_000_000
    output = node.output_snapshot(classified=True)
    assert [(m.ns, m.id, m.action) for m in output.markers] == [
        ('left_cones', 7, Marker.DELETE), ('right_cones', 7, Marker.ADD)]
    node.process()
    assert node.core.classified_keys == {('right_cones', 7)}
    assert node.output_snapshot().markers[-1].ns == 'blue_cones'


@pytest.mark.parametrize('reason', ['blank', 'conflict', 'ambiguous'])
def test_unusable_camera_observations_return_to_inferred_side(node, reason):
    """Old confirmed blue must not override LiDAR when the newest match is unusable."""
    for stamp in (10, 11, 12):
        observe(node, stamp)
    node.now_ns = 13 * SEC
    source = snapshot(13, namespace='right_cones')
    if reason == 'ambiguous':
        second = deepcopy(source.markers[0])
        second.id, second.pose.position.x = 8, .1
        source.markers.append(second)
    node.on_map(source)
    image, info = camera_pair(13, (255, 255, 0) if reason == 'conflict' else (0, 0, 255))
    if reason == 'blank':
        image.data = bytes(image.height * image.step)
    node.on_info(info)
    node.on_image(image)
    insert_tf(node, 13)
    node.process()
    assert node.core.evidence.labels()[7] == 'blue'
    adds = [m for m in node.output_snapshot(classified=True).markers if m.action == m.ADD]
    assert all(m.ns == 'right_cones' for m in adds)


NEW_IDS = range(100, 108)


def growing_map(stamp, count):
    """Cone 7 at the camera's center, plus `count` newer cones the camera never saw."""
    source = snapshot(stamp)
    for offset, cone_id in enumerate(NEW_IDS[:count]):
        extra = snapshot(stamp, 'cones', x=2. + offset, cone_id=cone_id).markers[0]
        source.markers.append(extra)
    return source


@pytest.mark.parametrize(
    'camera', ['fresh', 'stalled', 'late', 'stale', 'no_calibration', 'no_tf'])
def test_new_lidar_cones_reach_the_planner_however_the_camera_fails(node, camera):
    """
    Every LiDAR snapshot reaches cones_classified, with or without a usable image.

    Sim v2's odom_nan_v8_r2 drove off the end of a frozen planner cone map
    while the detector kept adding cones. A camera that stops, lags or never
    matches a map must not hold back new LiDAR cones: every message a
    depth-one planner could keep holds the newest map, with cones the camera
    never saw in their LiDAR namespace.
    """
    for stamp in (10, 11, 12):
        observe(node, stamp)
    assert node.core.evidence.labels() == {7: 'blue'}
    for step in range(1, len(NEW_IDS) + 1):
        stamp = 12 + step
        node.now_ns = stamp * SEC
        forget_outputs(node)
        node.on_map(growing_map(stamp, step))
        if camera == 'late':
            # No newer than the last image, so dropped on arrival.
            image, info = camera_pair(12)
        elif camera == 'stale':
            # Newer than the last image, but 0.7 s after the newest map
            # before it: outside map_max_age, so it never matches.
            image, info = camera_pair(stamp - 1)
            image.header.stamp.nanosec = info.header.stamp.nanosec = 700_000_000
        else:
            image, info = camera_pair(stamp)
        if camera != 'stalled':
            if camera != 'no_calibration':
                node.on_info(info)
            node.on_image(image)
            if camera in ('fresh', 'late', 'no_calibration'):
                insert_tf(node, stamp)
        node.now_ns = stamp * SEC + 50_000_000
        node.process()
        messages = published(node, 'classified')
        assert messages, 'no classified snapshot for a new LiDAR map'
        for message in messages:
            adds = {m.id: m for m in message.markers if m.action == Marker.ADD}
            assert set(adds) == {7, *NEW_IDS[:step]}
            assert {m.header.stamp.sec for m in adds.values()} == {stamp}
            assert all(adds[cone_id].ns == 'cones' for cone_id in NEW_IDS[:step])
    processed = 20 if camera == 'fresh' else 12
    assert node.core.processed_stamp == processed * 1_000_000_000


@pytest.mark.parametrize('namespace', ['left_cones', 'right_cones', 'cones'])
def test_orange_uses_lidar_geometry_for_planning_and_color_for_inspection(node, namespace):
    """Finish/exit orange stays plannable while the inspection map keeps its color."""
    for stamp in (10, 11, 12):
        observe(node, stamp, color=(255, 100, 0))
    node.now_ns = 12 * SEC
    node.on_map(snapshot(12, namespace=namespace))
    marker = node.output_snapshot(classified=True).markers[-1]
    assert marker.ns == namespace
    assert marker.id == 7
    assert node.output_snapshot().markers[-1].ns == 'orange_cones'


@pytest.mark.parametrize('topic', ['/lhr/perception/cones_fused',
                                   '/lhr/perception/cones_classified'])
def test_slow_viewer_can_replace_map_from_latest_snapshot_alone(node, topic):
    """A depth-one subscriber may skip removal messages but must not keep old IDs."""
    output = topic.rpartition('_')[2]
    node.on_map(snapshot(10))
    first = published(node, output)[-1]
    displayed = {(m.ns, m.id) for m in first.markers if m.action == Marker.ADD}
    assert any(cone_id == 7 for _, cone_id in displayed)
    node.on_map(MarkerArray())
    node.on_map(snapshot(20, cone_id=8))
    node.on_map(snapshot(21, cone_id=8))
    # Deliberately miss every transition sample, as a KEEP_LAST(1) viewer can.
    latest = published(node, output)[-1]
    assert any(m.action == Marker.ADD and m.header.stamp.sec == 21 for m in latest.markers)
    for marker in latest.markers:
        if marker.action == Marker.DELETEALL:
            displayed.clear()
        elif marker.action == Marker.DELETE:
            displayed.discard((marker.ns, marker.id))
        elif marker.action == Marker.ADD:
            displayed.add((marker.ns, marker.id))
    assert len(displayed) == 1
    assert next(iter(displayed))[1] == 8

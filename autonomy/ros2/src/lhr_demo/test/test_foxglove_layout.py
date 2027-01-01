"""The master Foxglove layout is the only layout, so it covers every way a run is viewed."""

import json
from pathlib import Path
import re
import subprocess

from rosbag2_py import ConverterOptions, SequentialWriter, StorageOptions, TopicMetadata

AUTONOMY = Path(__file__).resolve().parents[4]
LAYOUT = json.loads((AUTONOMY / 'ros2' / 'foxglove' / 'lhr_master.json').read_text())
PANELS = LAYOUT['configById']
STREAMER = AUTONOMY / 'testing' / 'tools' / 'livox' / 'livox_live.py'
BENCH = AUTONOMY / 'testing' / '2026-12-06-bench-session' / 'bench.launch.py'


def _leaves(node):
    if isinstance(node, str):
        return [node]
    return _leaves(node['first']) + _leaves(node['second'])


def _tabs():
    return {tab['title']: _leaves(tab['layout'])
            for tab in PANELS[LAYOUT['layout']]['tabs']}


def _visible(panel_id):
    return {topic for topic, config in PANELS[panel_id]['topics'].items()
            if config.get('visible', True)}


def _topics(panel):
    """Every topic a panel reads, without the message path."""
    paths = list(panel.get('topics', {}))
    paths += [series['value'] for series in panel.get('paths', [])]
    paths += [panel[key] for key in ('topicPath', 'path') if key in panel]
    return {re.split(r'[.{\[]', path, maxsplit=1)[0] for path in paths}


def test_every_panel_sits_in_exactly_one_tab():
    """A hand edit can orphan a panel or point a tab at a panel that is gone."""
    placed = [panel for panels in _tabs().values() for panel in panels]
    assert len(placed) == len(set(placed))
    assert set(placed) == set(PANELS) - {LAYOUT['layout']}


def test_the_kinematic_demo_draws_its_truth_and_detected_cones():
    """The kinematic demo's truth cones are /lhr/track/cones, not the Gazebo viewer copy."""
    tabs = _tabs()
    drive = next(p for p in tabs['Drive'] if p.startswith('3D!'))
    perception = next(p for p in tabs['Perception'] if p.startswith('3D!'))
    kinematic = {'/lhr/track/cones', '/lhr/track/centerline', '/lhr/vehicle/body',
                 '/lhr/lidar/points', '/lhr/lidar/sensor'}
    assert kinematic <= _visible(drive)
    assert kinematic | {'/lhr/sensor/cones_detected'} <= _visible(perception)
    plotted = {series['value'] for panel in tabs['Drive']
               for series in PANELS[panel].get('paths', [])}
    assert {'/lhr/vehicle/cmd.drive.speed', '/lhr/vehicle/odom.twist.twist.linear.x',
            '/lhr/vehicle/cmd.drive.steering_angle'} <= plotted


def test_the_lidar_mount_moves_from_the_perception_tab():
    """lhr_lidar_sim's mount study sets mount_* in a parameter panel beside the cloud."""
    panels = _tabs()['Perception']
    assert any(panel.startswith('Parameters!') for panel in panels)


def test_the_bench_tab_reads_what_the_mid360_streamer_sends():
    """A renamed topic or field in livox_live.py would blank the bench tab."""
    source = STREAMER.read_text()
    sent = set(re.findall(r'"(/livox/\w+)"', source))
    panels = [PANELS[panel] for panel in _tabs()['Mid-360 bench']]
    assert set().union(*map(_topics, panels)) == sent
    for panel in panels:
        for series in panel.get('paths', []):
            field = series['value'].split('.')[1]
            assert f'"{field}"' in source, series['value']
        if 'followTf' in panel:
            assert f'child_frame_id="{panel["followTf"]}"' in source


def test_the_drive_tab_draws_a_live_sensor_bench_session():
    """bench.launch.py publishes the stack's names, so the bench has no layout of its own."""
    source = BENCH.read_text()
    published = set(re.findall(r"'(/lhr/[\w/]+)'", source))
    tabs = _tabs()
    drive = next(p for p in tabs['Drive'] if p.startswith('3D!'))
    assert {'/lhr/lidar/points', '/lhr/perception/cones_fused'} <= _visible(drive)
    assert '/lhr/lidar/points' in published
    images = [PANELS[p]['imageMode'] for p in tabs['Drive'] if p.startswith('Image!')]
    assert {mode['imageTopic'] for mode in images} >= {
        '/lhr/sensor/zed2i/left/image_rect/compressed',
        '/lhr/sensor/zed2i/right/image_rect/compressed'}
    # Every image the Drive tab draws comes out of the bench, with its calibration.
    for mode in images:
        assert mode['imageTopic'].removesuffix('/compressed') in published, mode
        assert mode['calibrationTopic'] in published, mode


def test_the_mission_and_safety_indicators_show_old_messages():
    """An indicator keeps its last value, so a dead safety_node would stay SAFETY OK."""
    scripts = {re.search(r'export const output = "(.*)"', script['sourceCode'])[1]
               for script in LAYOUT['userNodes'].values()}
    for tab in ('Drive', 'Mission and safety'):
        panels = {PANELS[panel].get('foxglovePanelTitle'): PANELS[panel] for panel in _tabs()[tab]
                  if panel.startswith('Indicator!')}
        for title in ('Mission', 'Safety'):
            assert _topics(panels[title]) == {f'/foxglove_script/{title.lower()}_state'}
            assert _topics(panels[title]) <= scripts
            colors = {rule['rawValue']: rule['color'] for rule in panels[title]['rules']}
            assert list(colors.values()).count(colors['OLD']) == 1
            assert panels[title]['fallbackColor'] != colors['OLD']


def test_the_layout_check_follows_a_script_to_its_topics(tmp_path):
    """Without this, a renamed safety topic would blank the indicator and pass the check."""
    bag = str(tmp_path / 'bag')
    writer = SequentialWriter()
    writer.open(StorageOptions(uri=bag, storage_id='mcap'), ConverterOptions('', ''))
    for i, (topic, kind) in enumerate([
            ('/lhr/mission/status', 'std_msgs/msg/String'),
            ('/lhr/vehicle/odom', 'nav_msgs/msg/Odometry')]):
        writer.create_topic(TopicMetadata(i, topic, kind, 'cdr'))
    writer.close()
    done = subprocess.run(
        [AUTONOMY / 'ros2' / 'scripts' / 'check_layout.sh', bag, 'Drive'],
        capture_output=True, text=True, timeout=60)
    assert done.returncode == 1, done.stderr
    assert 'Drive: Safety\n' in done.stderr
    assert 'Drive: Mission\n' not in done.stderr

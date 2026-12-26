"""Test the message counts and the live hand-offs with traces made in Python."""

import csv
import json

import handoff
from handoff import deliveries
import pytest
from summary import IMAGE, pair
from takes import count, FIELDS, START_S

TOPIC = '/points'
S = 1_000_000_000
# The player sends its first message at 100 s and its last at 110 s.
WINDOWS = {'run': (100 * S, 110 * S)}


def nodes(player, consumer, topic=TOPIC):
    """Start a publisher node and a subscriber node with the same handle values."""
    return [
        ('rcl_node_init', 90 * S, player, {'node_handle': 1, 'node_name': 'player'}),
        ('rcl_publisher_init', 90 * S, player,
         {'node_handle': 1, 'publisher_handle': 5, 'topic_name': topic}),
        ('rcl_node_init', 91 * S, consumer, {'node_handle': 2, 'node_name': 'consumer'}),
        # rclcpp adds the callback of the intra-process path before it names the subscription.
        ('rclcpp_subscription_callback_added', 91 * S, consumer,
         {'subscription': 9, 'callback': 10}),
        ('rcl_subscription_init', 91 * S, consumer,
         {'node_handle': 2, 'subscription_handle': 5, 'rmw_subscription_handle': 6,
          'topic_name': topic}),
        ('rclcpp_subscription_init', 91 * S, consumer,
         {'subscription_handle': 5, 'subscription': 9}),
    ]


def send(pid, ns, name='rcl_publish'):
    """Publish one message."""
    return name, ns, pid, {'publisher_handle': 5}


def take(pid, ns, source, taken=1):
    """Take the message that was sent at source."""
    return 'rmw_take', ns, pid, {
        'rmw_subscription_handle': 6, 'source_timestamp': source, 'taken': taken}


def call(pid, ns, intra=0):
    """Start the callback of the consumer."""
    return 'callback_start', ns, pid, {'callback': 10, 'is_intra_process': intra}


def test_count_leaves_out_discovery_and_keeps_a_late_take():
    start, end = WINDOWS['run']
    steady = int(start + START_S * S)
    events = nodes(1, 2) + [
        send(1, start), send(1, start + S), take(2, start + S + 1_000_000, start + S),
        send(1, steady), take(2, steady + 2_000_000, steady),
        send(1, steady + S),  # lost
        take(2, steady + S, 0, taken=0),
        send(1, end), take(2, end + 4_000_000, end),
        send(1, end + 1), take(2, end + S, end + 1),
    ]

    assert count(events, WINDOWS) == [
        ('run', 'consumer', TOPIC, 3, 2, 1.0, [2.0, 4.0])]


def test_count_reports_a_subscriber_that_takes_nothing():
    steady = int(WINDOWS['run'][0] + START_S * S)
    (row,) = count([*nodes(1, 2), send(1, steady)], WINDOWS)

    assert row[:5] == ('run', 'consumer', TOPIC, 1, 0)


def test_count_gives_each_run_its_own_messages():
    windows = {'first': (100 * S, 110 * S), 'second': (200 * S, 210 * S)}
    later = [(name, ns + 100 * S, pid, fields) for name, ns, pid, fields in nodes(3, 4)]
    events = [*nodes(1, 2), send(1, 105 * S), take(2, 105 * S + 1, 105 * S),
              *later, send(3, 205 * S), send(3, 206 * S), take(4, 206 * S + 1, 206 * S)]

    assert [row[:5] for row in count(events, windows)] == [
        ('first', 'consumer', TOPIC, 1, 1), ('second', 'consumer', TOPIC, 2, 1)]


def test_deliveries_match_the_publication_of_the_message_that_arrived():
    # The first message is lost. The second arrives after the third was sent.
    events = nodes(1, 2) + [
        send(1, 100), send(1, 200), send(1, 300),
        take(2, 310, 205), call(2, 311), take(2, 320, 305), call(2, 321)]

    assert deliveries(events, TOPIC, 'consumer') == ([100, 200, 300], [(200, 311), (300, 321)],
                                                     {1, 2})


def test_deliveries_in_one_process_have_no_take():
    events = nodes(1, 1) + [
        send(1, 100, 'rclcpp_intra_publish'), call(1, 104, intra=1),
        send(1, 200, 'rclcpp_intra_publish'), call(1, 207, intra=1)]

    assert deliveries(events, TOPIC, 'consumer') == ([100, 200], [(100, 104), (200, 207)], {1})


def test_deliveries_ignore_other_topics_and_other_subscribers():
    events = [*nodes(1, 2, '/other'), send(1, 100), take(2, 101, 100), call(2, 102)]

    assert deliveries(events, TOPIC, 'consumer') == ([], [], set())
    assert deliveries([*nodes(1, 2), send(1, 100), take(2, 101, 100), call(2, 102)],
                      TOPIC, 'someone_else') == ([100], [], {1})


def capture(tmp_path, monkeypatch, name, events):
    """Make a capture folder of 1 s, with 20 ms of CPU time in each process."""
    folder = tmp_path / name
    folder.mkdir()
    (folder / 'start_ns').write_text(str(100 * S))
    (folder / 'end_ns').write_text(str(101 * S))
    monkeypatch.setattr(handoff, 'read_events', lambda path: events)
    monkeypatch.setattr(handoff, 'cpu_window', lambda path, pids, start, end:
                        dict.fromkeys(pids, .02))
    return folder


def container(pid, topic, consumer, delay_ns):
    """Give two messages to a node in the same process. The second is after the capture."""
    first = [(name, ns, pid, {**fields, **({'node_name': consumer} if ns == 91 * S and
                                           'node_name' in fields else {})})
             for name, ns, _, fields in nodes(pid, pid, topic)]
    sent = 100 * S + 5
    return [*first, send(pid, sent, 'rclcpp_intra_publish'), call(pid, sent + delay_ns, intra=1),
            send(pid, 101 * S, 'rclcpp_intra_publish'), call(pid, 101 * S + 1, intra=1)]


def test_a_capture_of_both_containers_gives_one_row_for_each_edge(tmp_path, monkeypatch):
    events = [*container(1, *handoff.EDGES['lidar'], 400_000),
              *container(2, *handoff.EDGES['camera'], 1_500_000)]
    folder = capture(tmp_path, monkeypatch, '30W-both-intra-r1', events)

    rows = [dict(zip(handoff.FIELDS, row, strict=True)) for row in handoff.report(folder)]

    assert [(row['edge'], row['path'], row['sent'], row['delivered'], row['p50_ms'],
             row['cpu_ms_per_delivery']) for row in rows] == [
        ('lidar', 'intra', 1, 1, '0.400', '20.000'), ('camera', 'intra', 1, 1, '1.500', '20.000')]


def test_a_capture_with_no_message_is_refused(tmp_path, monkeypatch):
    folder = capture(tmp_path, monkeypatch, 'MAXN-lidar-apart-r1', nodes(1, 2))

    with pytest.raises(ValueError, match='no message arrived'):
        list(handoff.report(folder))


def test_pair_keeps_the_lost_images_apart_from_the_other_messages(tmp_path):
    folder = tmp_path / 'stack' / '30W-32mb-skidpad-r2'
    folder.mkdir(parents=True)
    node = {'run': '30W-cpp', 'cpu_cores': '0.250', 'rss_mb': '60', 'scans_processed': '0.990',
            'age_p50_ms': '200', 'age_p95_ms': '250', 'age_max_ms': '300',
            'stack_cores': '1.2', 'watts_mean': '7.5'}
    with (folder / 'headroom.csv').open('w', newline='') as stream:
        writer = csv.DictWriter(stream, ['node', *node])
        writer.writeheader()
        writer.writerows([{**node, 'node': 'camera_lidar_fusion'}, {**node, 'node': 'ekf_node'},
                          {**node, 'node': 'static TFs'}])
    with folder.with_name(folder.name + '.takes.csv').open('w', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(FIELDS)
        for name, topic, sent, taken in (
                ('camera_lidar_fusion', IMAGE, 100, 75), ('ekf_node', '/imu', 200, 199),
                ('ekf_node', '/lhr/vehicle/odom_truth', 50, 1), ('headroom_probe', '/imu', 9, 0)):
            writer.writerow(['30W-cpp', name, topic, sent, taken, 0, 1, 1, 1])

    (folder / '30W-cpp').mkdir()
    (folder / '30W-cpp' / 'player.json').write_text(json.dumps({
        'start_ns': 1e9, 'end_ns': 3e9,
        'late_ms': {'/imu': {'max': 331.4}, '/none': {'max': None}}}))
    (folder / '30W-cpp' / 'tegrastats.log').write_text(''.join(
        f'01-01-1970 00:00:0{second} RAM 1/2MB CPU [{cpu},off] GR3D_FREQ 0% tj@{heat}C/50C\n'
        for second, cpu, heat in ((0, '99%@2000,99%@2000', 90), (1, '50%@1000,0%@2000', 47.5),
                                  (2, '50%@2000,50%@1000', 48.5))))

    (row,) = pair(folder)

    assert (row['part'], row['mode'], row['segment'], row['recording'], row['repeat'],
            row['impl']) == ('stack', '30W', '32mb', 'skidpad', '2', 'cpp')
    assert (row['fusion_images_pct'], row['other_taken_pct']) == ('75.00', '99.50')
    assert (row['classifier_images_pct'], row['scans_pct'], row['rss_mb']) == ('', '99.0', '120')
    assert row['cpu_ekf_node'] == '0.250'
    # Loads of 0.5 and 1.5 core GHz. The line before the first message does not count.
    assert (row['core_ghz'], row['tj_max_c'], row['late_max_ms']) == ('1.00', '48.5', '331')

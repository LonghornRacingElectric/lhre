"""Test the benchmark plan and trace matching with deterministic inputs."""

import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from edge_trace import Event, samples, summarize
from whole_stack import INPUTS, LAUNCH, check_executables, check_run, plan


TOPIC = '/test/points'
PUB = '/lidar/publisher'
SUB = '/consumer'
EPOCH = 1_760_000_000_000_000_000


def event(name, pid, *, dt=0, **fields):
    """Make one event with the Jazzy trace field names."""
    return Event(name, EPOCH + dt, pid, fields)


def trace(intra=False):
    """Give both endpoints the same numeric handles to test process scoping."""
    producer = 42
    consumer = 42 if intra else 43
    node = 2 if intra else 1
    return [
        event('rcl_node_init', producer, node_handle=1, node_name='publisher',
              namespace='/lidar'),
        event('rcl_node_init', consumer, node_handle=node, node_name='consumer',
              namespace='/'),
        event('rcl_publisher_init', producer, node_handle=1, publisher_handle=6,
              topic_name=TOPIC),
        event('rcl_subscription_init', consumer, node_handle=node,
              subscription_handle=6, topic_name=TOPIC),
        event('rclcpp_subscription_init', consumer, subscription_handle=6, subscription=7),
        event('rclcpp_subscription_callback_added', consumer, subscription=7, callback=8),
        event('rclcpp_intra_publish' if intra else 'rcl_publish', producer,
              dt=1_000_000_000, publisher_handle=6),
        event('callback_start', consumer, dt=1_000_003_000, callback=8,
              is_intra_process=int(intra)),
        event('rclcpp_intra_publish' if intra else 'rcl_publish', producer,
              dt=3_000_000_000, publisher_handle=6),
        event('callback_start', consumer, dt=3_000_007_000, callback=8,
              is_intra_process=int(intra)),
    ]


class EdgeTraceTest(unittest.TestCase):
    """Accept an isolated edge and refuse an ambiguous measurement."""

    def test_transport_and_latency(self):
        for mode in ('intra', 'inter'):
            with self.subTest(mode=mode):
                result = summarize(trace(mode == 'intra'), TOPIC, PUB, SUB, mode)
                self.assertEqual(result['sample_count'], 2)
                self.assertEqual(result['p50_us'], 3.0)
                self.assertEqual(result['p99_us'], 7.0)
                self.assertEqual(result['process_ids'], [42] if mode == 'intra' else [42, 43])

    def test_crop_preserves_endpoint_registration(self):
        values, *_ = samples(trace(), TOPIC, PUB, SUB, 'inter', end_ns=EPOCH + 2_000_000_000)
        self.assertEqual(values, [3000])

    def test_overlapping_publications_fail(self):
        events = trace()
        events.insert(-1, event('rcl_publish', 42, dt=3_000_001_000, publisher_handle=6))
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            samples(events, TOPIC, PUB, SUB, 'inter')

    def test_dds_copy_during_intra_fails(self):
        events = trace(intra=True)
        events.insert(-1, event('rcl_publish', 42, dt=3_000_001_000, publisher_handle=6))
        with self.assertRaisesRegex(ValueError, 'wrong transport'):
            samples(events, TOPIC, PUB, SUB, 'intra')

    def test_second_publisher_fails_even_if_it_never_publishes(self):
        events = trace()
        events.insert(0, event('rcl_publisher_init', 53, topic_name=TOPIC, publisher_handle=6))
        with self.assertRaisesRegex(ValueError, 'Found 2'):
            samples(events, TOPIC, PUB, SUB, 'inter')

    def test_dropped_final_delivery_fails(self):
        with self.assertRaisesRegex(ValueError, 'final publication'):
            samples(trace()[:-1], TOPIC, PUB, SUB, 'inter')

    def test_callback_mode_must_match_trace_mode(self):
        events = trace(intra=True)
        events[-1] = event('callback_start', 42, dt=3_000_007_000, callback=8,
                           is_intra_process=0)
        with self.assertRaisesRegex(ValueError, 'different delivery mode'):
            samples(events, TOPIC, PUB, SUB, 'intra')

    def test_cpu_counts_each_process_once(self):
        with TemporaryDirectory() as temp:
            proc = Path(temp) / 'proc.csv'
            with proc.open('w', newline='') as output:
                writer = csv.writer(output)
                writer.writerow(['t', 'name', 'pid', 'cpu_s', 'main_cpu_s', 'rss_mb'])
                for pid, cpu in [(42, 2), (43, 1)]:
                    for t in range(5):
                        writer.writerow([EPOCH // 10**9 + t, 'node', pid, t * cpu, 0, 0])
            inter = summarize(trace(), TOPIC, PUB, SUB, 'inter', proc)
            intra = summarize(trace(intra=True), TOPIC, PUB, SUB, 'intra', proc)
            self.assertAlmostEqual(inter['total_cpu_ms_per_delivery'], 3000, places=1)
            self.assertAlmostEqual(intra['total_cpu_ms_per_delivery'], 2000, places=1)

    def test_cpu_samples_must_bracket_trace(self):
        with TemporaryDirectory() as temp:
            proc = Path(temp) / 'proc.csv'
            proc.write_text('t,pid,cpu_s\n1760000002,42,1.0\n1760000003,42,2.0\n')
            with self.assertRaisesRegex(ValueError, 'bracket'):
                summarize(trace(intra=True), TOPIC, PUB, SUB, 'intra', proc)


class WholeStackTest(unittest.TestCase):
    """Protect the same-input comparison and failure checks."""

    def test_uses_one_bag_and_retains_argument_boundaries(self):
        with TemporaryDirectory(prefix='same bag ') as temp:
            run = Path(temp)
            bag = run / 'bag'
            bag.mkdir()
            (bag / 'metadata.yaml').touch()
            recorded = ['output_csv:=/old/path', 'world:=/path with spaces/world.sdf',
                        'detector_impl:=python', 'lidar_ground_model:=plane']
            (run / 'args.txt').write_text('\n'.join(LAUNCH + recorded))
            commands = plan(run, 'MAXN', ['detector_impl:=python'], ['detector_impl:=cpp'])
            self.assertEqual(commands[0][2:4], [str(bag), recorded[1]])
            self.assertEqual(commands[0][2:4], commands[1][2:4])
            self.assertEqual(commands[0][-2:], ['detector_impl:=python', 'lidar_ground_model:=band'])
            self.assertEqual(commands[1][-2:], ['detector_impl:=cpp', 'lidar_ground_model:=band'])
            self.assertNotIn('detector_impl:=python', commands[1])

    def test_refuses_the_same_effective_settings(self):
        with TemporaryDirectory() as temp:
            run = Path(temp)
            (run / 'bag').mkdir()
            (run / 'bag' / 'metadata.yaml').touch()
            (run / 'args.txt').write_text('\n'.join(LAUNCH + ['detector_impl:=cpp']))
            with self.assertRaisesRegex(ValueError, 'different'):
                plan(run, 'MAXN', [], ['detector_impl:=cpp'])

    def test_validates_power_mode_and_sensor_inputs(self):
        with TemporaryDirectory() as temp:
            run = Path(temp)
            (run / 'machine.txt').write_text('nvpmodel=NV Power Mode: MODE_30W 2\nplayer_exit=0\n')
            (run / 'proc.csv').touch()
            (run / 'probe.json').touch()
            sent = dict.fromkeys(INPUTS, 3)
            player = {'sent': sent, 'start_ns': 0, 'end_ns': 1}
            (run / 'player.json').write_text(json.dumps(player))
            self.assertEqual(check_run(run, '30W'), sent)
            with self.assertRaisesRegex(ValueError, 'power mode'):
                check_run(run, 'MAXN')
            del sent[INPUTS[-1]]
            (run / 'player.json').write_text(json.dumps(player))
            with self.assertRaisesRegex(ValueError, 'Missing replay inputs'):
                check_run(run, '30W')

    def test_rejects_a_node_that_died_before_the_stop(self):
        died = '[ERROR] [ekf_node-7]: process has died [pid 42, exit code 1]\n'
        stop = '[WARNING] [launch]: user interrupted with ctrl-c (SIGINT)\n'
        with TemporaryDirectory() as temp:
            run = Path(temp)
            (run / 'machine.txt').write_text(
                f'nvpmodel=NV Power Mode: MAXN 0\nplayer_exit=0\ndied: {died}')
            for name in ('probe.json', 'proc.csv'):
                (run / name).touch()
            sent = dict.fromkeys(INPUTS, 3)
            (run / 'player.json').write_text(
                json.dumps({'sent': sent, 'start_ns': 0, 'end_ns': 1}))
            # The interrupt that ends each replay makes Python nodes exit with 1.
            (run / 'launch.log').write_text(stop + died)
            self.assertEqual(check_run(run, 'MAXN'), sent)
            for log in (died + stop, died):
                (run / 'launch.log').write_text(log)
                with self.assertRaisesRegex(ValueError, 'stack failed'):
                    check_run(run, 'MAXN')

    def test_checks_the_executables_started_by_each_launch(self):
        expected_python = {'lidar_cone_detector'}
        expected_cpp = {'lidar_cone_detector_cpp'}
        with TemporaryDirectory() as temp:
            run = Path(temp)
            launch = run / 'launch.log'
            launch.write_text('[INFO] [lidar_cone_detector-1]: process started with pid [42]\n')
            (run / 'proc.csv').write_text(
                'pid,name\n'
                '42,lidar_cone_detector[lidar_cone_detector]\n'
                '43,lidar_cone_detector_cpp[lidar_cone_detector]\n'
            )
            check_executables(run, expected_python, expected_cpp)
            with self.assertRaisesRegex(ValueError, 'Missing executables.*lidar_cone_detector_cpp'):
                check_executables(run, expected_cpp, expected_python)
            with launch.open('a') as stream:
                stream.write('[INFO] [lidar_cone_detector_cpp-2]: process started with pid [43]\n')
            with self.assertRaisesRegex(ValueError, 'Unexpected executables.*lidar_cone_detector'):
                check_executables(run, expected_cpp, expected_python)
            launch.write_text('[INFO] [lidar_cone_detector_cpp-2]: process started with pid [43]\n')
            check_executables(run, expected_cpp, expected_python)


if __name__ == '__main__':
    unittest.main()

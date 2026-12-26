#!/usr/bin/env python3
"""
Report the live hand-offs of edges.sh: deliveries, latency and CPU.

    handoff.py OUT.csv CAPTURE_DIR...

The latency is from the publication to the start of the callback, as in
edge_trace.py. That tool rejects a capture with a lost message. This one
counts the losses: rmw_take gives the source time of each message that the
consumer took, and that time finds its publication. The CPU is that of the
driver and the consumer processes, for each delivery.
"""
from bisect import bisect_right
from collections import defaultdict
import csv
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / 'tools' / 'perception_zero_copy')]
from edge_trace import cpu_window  # noqa: E402
from takes import percentile, read_events  # noqa: E402

EDGES = {'lidar': ('/lhr/lidar/points', 'lidar_cone_detector'),
         'camera': ('/lhr/sensor/zed2i/left/image_rect', 'camera_lidar_fusion')}
FIELDS = ['capture', 'mode', 'edge', 'path', 'sent', 'delivered', 'p50_ms', 'p95_ms', 'p99_ms',
          'max_ms', 'cpu_ms_per_delivery']


def deliveries(events, topic, consumer):
    """Return the publication times, the (publication, callback) pairs and the process IDs."""
    init = defaultdict(list)
    for name, _, pid, fields in events:
        if name.endswith(('_init', '_added')):
            init[name].append((pid, fields))
    nodes = {(pid, int(f['node_handle'])) for pid, f in init['rcl_node_init']
             if str(f['node_name']) == consumer}
    pubs = {(pid, int(f['publisher_handle'])) for pid, f in init['rcl_publisher_init']
            if str(f['topic_name']) == topic}
    subs = [(pid, f) for pid, f in init['rcl_subscription_init']
            if str(f['topic_name']) == topic and (pid, int(f['node_handle'])) in nodes]
    takers = {(pid, int(f['rmw_subscription_handle'])) for pid, f in subs}
    handles = {(pid, int(f['subscription_handle'])) for pid, f in subs}
    # The intra-process path has its own subscription object, with the same handle.
    objects = {(pid, int(f['subscription'])) for pid, f in init['rclcpp_subscription_init']
               if (pid, int(f['subscription_handle'])) in handles}
    callbacks = {(pid, int(f['callback'])) for pid, f in init['rclcpp_subscription_callback_added']
                 if (pid, int(f['subscription'])) in objects}

    sends, pairs, taken = [], [], None
    for name, ns, pid, fields in events:
        if name in ('rcl_publish', 'rclcpp_intra_publish'):
            if (pid, int(fields['publisher_handle'])) in pubs:
                sends.append(ns)
        elif name == 'rmw_take' and int(fields['taken']):
            if (pid, int(fields['rmw_subscription_handle'])) in takers:
                taken = int(fields['source_timestamp'])
        elif name == 'callback_start' and (pid, int(fields['callback'])) in callbacks:
            sent_by = ns if int(fields['is_intra_process']) else taken
            pairs.append((sends[bisect_right(sends, sent_by) - 1], ns))
    return sends, pairs, {pid for pid, _ in pubs | takers}


def report(path):
    """Yield the row of each edge in one capture."""
    edges = path.name.split('-')[1]
    events = list(read_events(path / 'trace'))
    for edge in EDGES if edges == 'both' else [edges]:
        yield row(path, edge, events)


def row(path, edge, events):
    """Return the row of one edge."""
    mode, _, how, _ = path.name.split('-')
    start, end = (int((path / name).read_text()) for name in ('start_ns', 'end_ns'))
    sends, pairs, pids = deliveries(events, *EDGES[edge])
    sends = [ns for ns in sends if start <= ns < end]
    pairs = [pair for pair in pairs if start <= pair[0] < end]
    if len({send for send, _ in pairs}) != len(pairs):
        raise ValueError(f'{path}: two callbacks have the same publication.')
    if not pairs:
        raise ValueError(f'{path}: no message arrived.')
    delays = [(callback - send) / 1e6 for send, callback in pairs]
    cpu = sum(cpu_window(path / 'proc.csv', pids, start, end).values())
    return [path.name, mode, edge, how, len(sends), len(pairs)] + [
        f'{value:.3f}' for value in (*(percentile(delays, f) for f in (.5, .95, .99)),
                                     max(delays), 1e3 * cpu / len(pairs))]


def main():
    """Write one row for each capture."""
    with open(sys.argv[1], 'w', newline='') as stream:
        writer = csv.writer(stream, lineterminator='\n')
        writer.writerow(FIELDS)
        writer.writerows(cells for path in sys.argv[2:] for cells in report(Path(path)))


if __name__ == '__main__':
    main()

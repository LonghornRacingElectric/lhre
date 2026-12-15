#!/usr/bin/env python3
"""Measure one isolated ROS 2 edge from Jazzy trace events on one host."""

import argparse
from bisect import bisect_left
import csv
from dataclasses import dataclass
from itertools import pairwise
import json
import math
from pathlib import Path
import sys


INIT_EVENTS = {
    'rcl_node_init',
    'rcl_publisher_init',
    'rcl_subscription_init',
    'rclcpp_subscription_init',
    'rclcpp_subscription_callback_added',
}
DELIVERY_EVENTS = {'rcl_publish', 'rclcpp_intra_publish', 'callback_start'}


@dataclass(frozen=True)
class Event:
    """A ROS trace event and its process-local fields."""

    name: str
    ns: int
    pid: int
    fields: dict

    def key(self, field):
        """Scope a pointer or handle to its process."""
        return self.pid, self.fields[field]


def read_events(path, require_unix_clock=False):
    """Read a Common Trace Format capture with the system Babeltrace bindings."""
    import bt2

    discarded = (bt2._DiscardedEventsMessageConst, bt2._DiscardedPacketsMessageConst)
    for message in bt2.TraceCollectionMessageIterator(str(path)):
        if isinstance(message, discarded):
            raise ValueError('The trace lost events or packets. Capture it again.')
        if not isinstance(message, bt2._EventMessageConst):
            continue
        item = message.event
        provider, _, name = item.name.partition(':')
        if provider != 'ros2' or name not in INIT_EVENTS | DELIVERY_EVENTS:
            continue
        context = item.common_context_field
        if context is None or 'vpid' not in context:
            raise ValueError('The trace needs the vpid context field.')
        fields = {
            key: str(value) if key in {'namespace', 'node_name', 'topic_name'} else int(value)
            for key, value in item.payload_field.items()
        }
        clock = message.default_clock_snapshot
        if require_unix_clock and not clock.clock_class.origin_is_unix_epoch:
            raise ValueError('The trace clock needs a Unix epoch for CPU samples.')
        yield Event(name, clock.ns_from_origin, int(context['vpid']), fields)


def only(keys, label):
    """Require one matching traced endpoint."""
    if len(keys) != 1:
        raise ValueError(f'Expected one {label}. Found {len(keys)}.')
    return next(iter(keys))


def endpoints(events, topic, publisher, subscriber):
    """Resolve exact node and topic names to a publisher and callback handles."""
    nodes = {
        event.key('node_handle'): (
            event.fields['namespace'].rstrip('/') + '/' + event.fields['node_name'])
        for event in events if event.name == 'rcl_node_init'
    }
    pubs = [event for event in events if event.name == 'rcl_publisher_init'
            and event.fields['topic_name'] == topic]
    pub = only({event.key('publisher_handle') for event in pubs}, f'publisher for {topic}')
    if {nodes.get(event.key('node_handle')) for event in pubs} != {publisher}:
        raise ValueError(f'The trace publisher for {topic} is not {publisher}.')
    sub = only({event.key('subscription_handle') for event in events
                if event.name == 'rcl_subscription_init'
                and event.fields['topic_name'] == topic
                and nodes.get(event.key('node_handle')) == subscriber},
               f'subscription for {subscriber} on {topic}')
    objects = {event.key('subscription') for event in events
               if event.name == 'rclcpp_subscription_init'
               and event.key('subscription_handle') == sub}
    callbacks = {event.key('callback') for event in events
                 if event.name == 'rclcpp_subscription_callback_added'
                 and event.key('subscription') in objects}
    if not callbacks:
        raise ValueError(f'No callback registration for {subscriber} on {topic}.')
    return pub, sub, callbacks


def samples(events, topic, publisher, subscriber, mode, start_ns=None, end_ns=None):
    """Match only unambiguous publish and callback pairs in a drained trace."""
    pub, sub, callbacks = endpoints(events, topic, publisher, subscriber)
    intra = mode == 'intra'
    if intra and pub[0] != sub[0]:
        raise ValueError('Intra-process endpoints must have the same process ID.')
    send_name = 'rclcpp_intra_publish' if intra else 'rcl_publish'
    alternate_name = 'rcl_publish' if intra else 'rclcpp_intra_publish'
    if start_ns is not None and end_ns is not None and start_ns >= end_ns:
        raise ValueError('The trace window must start before it ends.')
    pending = None
    first = last = None
    delays = []
    for event in events:
        if start_ns is not None and event.ns < start_ns:
            continue
        if end_ns is not None and event.ns >= end_ns:
            break
        if event.name == alternate_name and event.key('publisher_handle') == pub:
            raise ValueError('The publisher used both transports or the wrong transport.')
        if event.name == send_name and event.key('publisher_handle') == pub:
            if pending is not None:
                raise ValueError('Two publications preceded one callback. The pairing is ambiguous.')
            pending = event.ns
            if first is None:
                first = pending
        elif event.name == 'callback_start' and event.key('callback') in callbacks:
            if bool(event.fields['is_intra_process']) != intra:
                raise ValueError('The callback used a different delivery mode.')
            if pending is None or event.ns < pending:
                raise ValueError('A callback has no earlier unmatched publication.')
            delays.append(event.ns - pending)
            last = event.ns
            pending = None
    if pending is not None:
        raise ValueError('The final publication has no callback.')
    if not delays:
        raise ValueError('The trace has no matched deliveries.')
    return delays, first, last, sorted({pub[0], sub[0]})


def cpu_window(path, pids, start_ns, end_ns):
    """Interpolate each process CPU counter at the edges of the trace window."""
    points = {pid: [] for pid in pids}
    with path.open(newline='') as source:
        for row in csv.DictReader(source):
            pid = int(row['pid'])
            if pid in points:
                cpu = float(row['cpu_s'])
                if not math.isfinite(cpu) or cpu < 0:
                    raise ValueError(f'Invalid CPU time for PID {pid}.')
                points[pid].append((round(float(row['t']) * 1e9), cpu))

    def at(rows, stamp, pid):
        times = [t for t, _ in rows]
        idx = bisect_left(times, stamp)
        if idx < len(rows) and rows[idx][0] == stamp:
            return rows[idx][1]
        if idx == 0 or idx == len(rows):
            raise ValueError(f'CPU samples for PID {pid} do not bracket the trace window.')
        t0, c0 = rows[idx - 1]
        t1, c1 = rows[idx]
        return c0 + (c1 - c0) * (stamp - t0) / (t1 - t0)

    totals = {}
    for pid, rows in points.items():
        rows.sort()
        if any(a[0] >= b[0] or a[1] > b[1] for a, b in pairwise(rows)):
            raise ValueError(f'The CPU samples for PID {pid} are inconsistent.')
        totals[pid] = at(rows, end_ns, pid) - at(rows, start_ns, pid)
    return totals


def summarize(events, topic, publisher, subscriber, mode, proc=None,
              start_ns=None, end_ns=None):
    """Report latency and optional endpoint process CPU with explicit units."""
    delays, start, end, pids = samples(
        list(events), topic, publisher, subscriber, mode, start_ns, end_ns)
    delays.sort()

    def percentile(fraction):
        return delays[math.ceil(fraction * len(delays)) - 1] / 1e3

    result = {
        'topic': topic,
        'publisher': publisher,
        'subscriber': subscriber,
        'mode': mode,
        'sample_count': len(delays),
        'p50_us': percentile(.5),
        'p95_us': percentile(.95),
        'p99_us': percentile(.99),
        'max_us': delays[-1] / 1e3,
        'process_ids': pids,
        'first_publish_ns': start,
        'last_callback_ns': end,
        'window_s': (end - start) / 1e9,
    }
    if proc is not None:
        cpu = cpu_window(proc, pids, start, end)
        result['endpoint_process_cpu_s'] = cpu
        result['total_cpu_ms_per_delivery'] = 1e3 * sum(cpu.values()) / len(delays)
    return result


def main():
    """Parse a trace and write a JSON report to standard output."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trace', type=Path)
    parser.add_argument('--topic', required=True)
    parser.add_argument('--publisher', required=True)
    parser.add_argument('--subscriber', required=True)
    parser.add_argument('--mode', choices=('intra', 'inter'), required=True)
    parser.add_argument('--start-ns', type=int, help='First event time to include.')
    parser.add_argument('--end-ns', type=int, help='First event time to exclude.')
    parser.add_argument('--proc', type=Path, help='CSV from the headroom process sampler.')
    args = parser.parse_args()
    try:
        events = read_events(args.trace, require_unix_clock=args.proc is not None)
        result = summarize(events, args.topic, args.publisher, args.subscriber,
                           args.mode, args.proc, args.start_ns, args.end_ns)
    except ImportError:
        parser.exit(2, 'Install the system python3-bt2 package and use /usr/bin/python3.\n')
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        parser.exit(2, f'{exc}\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    sys.exit(main())

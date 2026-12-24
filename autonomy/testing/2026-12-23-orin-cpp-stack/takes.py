#!/usr/bin/env python3
"""
Count the messages that each node took in a replay, from an rmw_take trace.

    takes.py OUT.csv RUN_DIR.trace RUN_DIR...

rmw_take has the source time of each message, for Python and for C++ nodes.
So a message counts if its publisher sent it in the window, also when the
node took it later. The window starts START_S after the first message of the
player, because a new publisher needs time to find each subscriber. first_s
is the time of the first message that the node took. `sent` counts the traced
publications on the topic. The delay is from the publication to the take, and
includes the wait for the executor of the node.
"""
from collections import defaultdict
import csv
import json
import math
from pathlib import Path
import sys

START_S = 3.0
FIELDS = ['run', 'node', 'topic', 'sent', 'taken', 'first_s',
          'delay_p50_ms', 'delay_p95_ms', 'delay_p99_ms']
SKIP = ('/rosout', '/parameter_events', '/clock')


def percentile(values, fraction):
    """Return the nearest-rank percentile, or NaN with no values."""
    values = sorted(values)
    return values[math.ceil(fraction * len(values)) - 1] if values else math.nan


def read_events(path):
    """Yield (name, time in ns, process ID, fields) for each ros2 event."""
    import bt2

    lost = (bt2._DiscardedEventsMessageConst, bt2._DiscardedPacketsMessageConst)
    for message in bt2.TraceCollectionMessageIterator(str(path)):
        if isinstance(message, lost):
            raise ValueError(f'{path} lost events. Capture it again.')
        if isinstance(message, bt2._EventMessageConst):
            event = message.event
            yield (event.name.partition(':')[2], message.default_clock_snapshot.ns_from_origin,
                   int(event.common_context_field['vpid']), event.payload_field)


def count(events, windows):
    """
    Return the rows (run, node, topic, sent, taken, first_s, delays in ms).

    windows maps each run to the times in ns of its first and last message.
    """
    nodes, pubs, subs = {}, {}, {}
    sent = defaultdict(int)
    first = {}
    delays = defaultdict(list)

    def run_at(stamp, skip_ns):
        return next((run for run, (start, end) in windows.items()
                     if start + skip_ns <= stamp <= end), None)

    for name, ns, pid, fields in events:
        if name == 'rcl_node_init':
            nodes[pid, int(fields['node_handle'])] = str(fields['node_name'])
        elif name == 'rcl_publisher_init':
            pubs[pid, int(fields['publisher_handle'])] = str(fields['topic_name'])
        elif name == 'rcl_subscription_init':
            node = nodes.get((pid, int(fields['node_handle'])), '?')
            end = node, str(fields['topic_name'])
            subs[pid, int(fields['rmw_subscription_handle'])] = end
            # A subscriber that takes nothing still needs a row: use the next run to start.
            run = min((run for run, (start, _) in windows.items() if ns <= start),
                      key=lambda run: windows[run][0], default=None)
            if run:
                delays[run, *end] += []
        elif name == 'rcl_publish':
            topic = pubs.get((pid, int(fields['publisher_handle'])))
            if run := run_at(ns, START_S * 1e9):
                sent[run, topic] += 1
        elif name == 'rmw_take' and int(fields['taken']):
            source = int(fields['source_timestamp'])
            end = subs.get((pid, int(fields['rmw_subscription_handle'])))
            if end and (run := run_at(source, 0)):
                first.setdefault((run, *end), (source - windows[run][0]) / 1e9)
                if source >= windows[run][0] + START_S * 1e9:
                    delays[run, *end].append((ns - source) / 1e6)
    return [(*key, sent[key[0], key[2]], len(values), first.get(key, math.nan), values)
            for key, values in sorted(delays.items())]


def main():
    """Write one row for each subscription of each replay."""
    out, trace, *runs = map(Path, sys.argv[1:])
    windows = {}
    for run in runs:
        player = json.loads((run / 'player.json').read_text())
        windows[run.name] = player['start_ns'], player['end_ns']
    with out.open('w', newline='') as stream:
        writer = csv.writer(stream, lineterminator='\n')
        writer.writerow(FIELDS)
        for run, node, topic, sent, taken, first, delays in count(read_events(trace), windows):
            if topic not in SKIP and sent:
                writer.writerow([run, node, topic, sent, taken, f'{first:.3f}'] + [
                    f'{percentile(delays, fraction):.3f}' for fraction in (.5, .95, .99)])


if __name__ == '__main__':
    main()

#!/usr/bin/env python3
"""
End a sim run by sim time, with wall time only as a hang guard.

run_gate.sh and run_faults.sh start this next to each launch. It returns
when the run is over and writes one line to --out saying why: the reason,
the mission state it saw last, the sim seconds since the first /clock and
the wall seconds since it started. With --settle, the line also gives
metrics_node's outcome as metrics=OUTCOME once metrics_node published one.

    watch_run.py --cap 180 [--settle 5] [--hang 60] [--pid PID] [--out end.txt]

Reasons:
  finished  the mission reached FINISHED or EMERGENCY and --settle more sim
            seconds passed (only with --settle)
  metrics   metrics_node ended its run with an outcome other than lap, the
            mission did not reach FINISHED or EMERGENCY, and --settle more
            sim seconds passed (only with --settle). The mission does not
            know of an invalid lap, so the car would drive on
  cap       --cap sim seconds passed since the first /clock
  hung      /clock did not advance for --hang wall seconds (counted from
            start, so a sim that never starts is hung too)
  exited    the launch (--pid) ended on its own

A slow machine only makes a run take longer. Only a sim that stops is cut
short, and that run is marked hung so it can never pass.
"""

import argparse
import sys
import time

import rclpy
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.qos import (DurabilityPolicy, qos_profile_sensor_data, QoSProfile,
                       ReliabilityPolicy)
from rosgraph_msgs.msg import Clock
from std_msgs.msg import String

END_STATES = ('FINISHED', 'EMERGENCY')
# metrics_node publishes its outcome once, latched (lhr_metrics README). After
# a lap the mission ends its own run a few metres on, and that stop belongs in
# the bag, so only the other outcomes end the run here.
OUTCOME_TOPIC = '/lhr/metrics/outcome'
OUTCOME_QOS = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                         durability=DurabilityPolicy.TRANSIENT_LOCAL)
LAP = 'lap'


def alive(pid):
    """Return whether pid is running; an unreaped zombie counts as exited."""
    try:
        with open(f'/proc/{pid}/stat') as f:
            return f.read().rsplit(')', 1)[1].split()[0] != 'Z'
    except (OSError, IndexError):
        return False


class RunState:
    """What the watch saw: the sim clock, the mission state and metrics' outcome."""

    def __init__(self, wall_now):
        self.start = None  # first /clock, sim seconds
        self.sim = None  # latest /clock
        self.moved = wall_now  # wall time /clock last advanced
        self.state = ''
        self.ended = None  # sim time the mission reached an end state
        self.outcome = ''  # metrics_node's outcome
        self.scored = None  # sim time metrics_node ended its run without a lap

    def on_clock(self, now, wall_now):
        if self.start is None:
            self.start = now
        if self.sim is None or now > self.sim:
            self.moved = wall_now
        self.sim = now

    def on_status(self, state):
        self.state = state
        if self.ended is None and state in END_STATES:
            self.ended = self.sim if self.sim is not None else 0.0

    def on_outcome(self, outcome):
        if self.outcome:
            return
        self.outcome = outcome
        if outcome != LAP:
            self.scored = self.sim if self.sim is not None else 0.0

    def elapsed(self):
        return 0.0 if self.start is None else self.sim - self.start


def end_reason(run, wall_now, cap, settle=None, hang=60.0, launch_alive=True):
    """Return why the run is over, or None while it goes on."""
    sim = run.sim or 0.0
    if not launch_alive:
        return 'exited'
    if settle is not None:
        if run.ended is not None:
            # The mission's end wins, even when metrics ended first, so the
            # stop after FINISHED or EMERGENCY stays in the recording.
            if sim - run.ended >= settle:
                return 'finished'
        elif run.scored is not None and sim - run.scored >= settle:
            return 'metrics'
    if run.start is not None and run.elapsed() >= cap:
        return 'cap'
    if wall_now - run.moved >= hang:
        return 'hung'
    return None


def end_line(reason, run, wall_s):
    """Return the key=value line for end.txt."""
    line = (f'reason={reason} mission={run.state or "-"} '
            f'sim_s={run.elapsed():.1f} wall_s={wall_s:.1f}')
    # Last, so readers of the older line parse it unchanged.
    return line + (f' metrics={run.outcome}' if run.outcome else '')


class Watch(Node):
    """Feed the sim clock, the mission state and metrics' outcome to a RunState."""

    def __init__(self, settle):
        super().__init__('run_watch')
        self.run = RunState(time.monotonic())
        # Best effort matches any publisher; a dropped /clock sample costs nothing.
        self.create_subscription(Clock, '/clock', self._on_clock, qos_profile_sensor_data)
        if settle is not None:
            self.create_subscription(String, '/lhr/mission/status', self._on_status, 10)
            self.create_subscription(String, OUTCOME_TOPIC, self._on_outcome, OUTCOME_QOS)

    # Not _clock: rclpy's Node keeps its own clock under that name.
    def _on_clock(self, msg):
        self.run.on_clock(msg.clock.sec + msg.clock.nanosec * 1e-9, time.monotonic())

    def _on_status(self, msg):
        self.run.on_status(msg.data)

    def _on_outcome(self, msg):
        self.run.on_outcome(msg.data)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument('--cap', type=float, required=True, help='sim seconds')
    ap.add_argument('--settle', type=float,
                    help='sim seconds after FINISHED, EMERGENCY or a metrics outcome '
                         'other than lap')
    ap.add_argument('--hang', type=float, default=60.0, help='wall seconds')
    ap.add_argument('--pid', type=int, help='the launch; ends the watch when it exits')
    ap.add_argument('--out', help='file for the result line')
    args = ap.parse_args()

    rclpy.init()
    node = Watch(args.settle)
    started = time.monotonic()
    reason, code = None, 0
    try:
        while reason is None:
            rclpy.spin_once(node, timeout_sec=0.1)
            reason = end_reason(node.run, time.monotonic(), args.cap, args.settle, args.hang,
                                launch_alive=args.pid is None or alive(args.pid))
    except (KeyboardInterrupt, ExternalShutdownException):
        # Ctrl-C, or the runner stopping the run with TERM.
        reason, code = 'interrupted', 130
    line = end_line(reason, node.run, time.monotonic() - started)
    print(line, flush=True)
    if args.out:
        with open(args.out, 'w') as f:
            f.write(line + '\n')
    rclpy.try_shutdown()
    return code


if __name__ == '__main__':
    sys.exit(main())

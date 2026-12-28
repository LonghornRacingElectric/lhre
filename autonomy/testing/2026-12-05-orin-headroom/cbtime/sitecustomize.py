"""Time every rclpy callback of a launched node, without touching its code.

Put this directory on PYTHONPATH and set LHR_CBTIME_DIR. Every Python process
started with a `__node:=` remap (that is, every node `ros2 launch` starts)
then wraps each timer and subscription callback and, at exit, writes
<LHR_CBTIME_DIR>/<node>.csv with one row per call:

    key,start_ns,wall_ns,cpu_ns,stamp_ns

key is `sub:<topic>` or `timer:<period_ms>:<callback>`. start_ns is the wall
clock (CLOCK_REALTIME, the clock the stack stamps with off sim time), so rows
from different nodes line up with each other and with message stamps.
cpu_ns is the calling thread's CPU time. stamp_ns is the message's header
stamp (a MarkerArray's first marker), or 0. Two clock reads per call, so the
overhead is a few microseconds against callbacks of milliseconds.

A `pub:<topic>` row records one publish on a LINEAGE topic, with zero times.
These messages say which input a callback used, and report.py traces the
scan-to-command age with them. The first row of each topic has stamp 0. It
records the creation of the publisher, so a topic that a node never publishes
differs from a recording that did not watch the topic.

Python has one sitecustomize; this one shadows Ubuntu's, which only installs
apport's crash hook.
"""
import atexit
import os
import sys
import time

_DIR = os.environ.get('LHR_CBTIME_DIR')
_NAME = next((a[len('__node:='):] for a in sys.argv if a.startswith('__node:=')), None)
LINEAGE = (
    # The receive time of the scan behind each cone map.
    '/lhr/sensor/cones_detected/scan_received',
    # Only a map that moved the skidpad layout publishes one.
    '/lhr/skidpad/layout',
    # Only a command that follows the path publishes one.
    '/lhr/control/lookahead',
)


def _stamp(msg):
    header = getattr(msg, 'header', None)
    if header is None:
        markers = getattr(msg, 'markers', None)
        header = markers[0].header if markers else msg  # or a bare Header
    stamp = getattr(header, 'stamp', None)
    return 0 if stamp is None else stamp.sec * 1_000_000_000 + stamp.nanosec


def _install():
    import rclpy.node

    rows = []

    def timed(key, callback):
        def call(*args):
            w0 = time.time_ns()
            c0 = time.thread_time_ns()
            try:
                return callback(*args)
            finally:
                c1 = time.thread_time_ns()
                w1 = time.time_ns()
                stamp = 0
                if args and not isinstance(args[0], (bytes, bytearray)):
                    try:
                        stamp = _stamp(args[0])
                    except (AttributeError, TypeError):
                        stamp = 0
                rows.append((key, w0, w1 - w0, c1 - c0, stamp))
        return call

    create_publisher = rclpy.node.Node.create_publisher
    create_subscription = rclpy.node.Node.create_subscription
    create_timer = rclpy.node.Node.create_timer

    def publisher(self, msg_type, topic, *args, **kwargs):
        made = create_publisher(self, msg_type, topic, *args, **kwargs)
        if topic in LINEAGE:
            publish = made.publish
            rows.append((f'pub:{topic}', time.time_ns(), 0, 0, 0))

            def recorded(msg):
                rows.append((f'pub:{topic}', time.time_ns(), 0, 0, _stamp(msg)))
                publish(msg)
            made.publish = recorded
        return made

    def subscription(self, msg_type, topic, callback, *args, **kwargs):
        return create_subscription(
            self, msg_type, topic, timed(f'sub:{topic}', callback), *args, **kwargs)

    def timer(self, period, callback, *args, **kwargs):
        name = getattr(callback, '__name__', 'callback')
        return create_timer(
            self, period, timed(f'timer:{period * 1000:g}:{name}', callback), *args, **kwargs)

    rclpy.node.Node.create_publisher = publisher
    rclpy.node.Node.create_subscription = subscription
    rclpy.node.Node.create_timer = timer

    def dump():
        path = os.path.join(_DIR, f'{_NAME}.csv')
        with open(path, 'w') as out:
            out.write('key,start_ns,wall_ns,cpu_ns,stamp_ns\n')
            for row in rows:
                out.write(','.join(map(str, row)) + '\n')

    atexit.register(dump)


if _DIR and _NAME:
    _install()

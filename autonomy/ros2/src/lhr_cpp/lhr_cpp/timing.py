"""
Time a port's Python and C++ versions on recorded data, per message (ADR-020).

Two modes. Numbers that go in a PR come from jet-sone at stock clocks, and
every result records the clock state, since pinned and stock runs aren't
comparable (lhr_jetson).

``core`` times each core call through the port's parity adapter, in this
process: the bag's messages are decoded once first, then every step goes to
both implementations, alternating which goes first, for a few passes after
a warm-up pass. Per-call wall time and CPU time, so a core that starts
threads shows CPU above wall. This is the cost of the logic that was ported.

``node`` runs each version's executable as its own process and replays the
bag's input topics to it at the recorded rate, as ``ros2 bag play`` would,
counting its outputs and reading its CPU time from /proc. This is what the
port buys on the car: message conversion, the callback and publishing, the
way the 12/2 detector replay measured it. The node's idle CPU, measured
before the replay, is subtracted. ``--sim-time`` replays a sim bag on its
own /clock, for a node that compares its clock with the message stamps.

Run it as ``ros2 run lhr_cpp timing core|node``; ``--help`` lists the options.
"""

import argparse
import copy
import dataclasses
import json
import math
import os
import pathlib
import signal
import subprocess
import sys
import tempfile
import time
import traceback

from ament_index_python.packages import get_package_prefix, PackageNotFoundError
from lhr_cpp import bags, parity
import rclpy
from rclpy.executors import SingleThreadedExecutor
from rclpy.qos import DurabilityPolicy, LivelinessPolicy, QoSProfile, ReliabilityPolicy
from rclpy.serialization import deserialize_message
from rosgraph_msgs.msg import Clock
from rosidl_runtime_py.utilities import get_message

IMPLEMENTATIONS = ('python', 'cpp')

# Node mode publishes every input reliable and transient-local, which offers
# whatever a subscription asks for: tf2's /tf_static and a latched cone map
# (safety_node's, track_builder's) want transient-local, and a bag records
# them all as volatile. The node subscribes before the replay starts, so the
# history never reaches it late. Liveliness is spelled out (DDS's default)
# so rclpy's compatibility check can say OK rather than "can't tell".
INPUT_QOS = QoSProfile(depth=100, reliability=ReliabilityPolicy.RELIABLE,
                       durability=DurabilityPolicy.TRANSIENT_LOCAL,
                       liveliness=LivelinessPolicy.AUTOMATIC)

# A sim bag can hold /clock at 2500 Hz of sim time. Taking all of it in would
# cost a node more CPU than its work, so node mode replays it at 100 Hz.
CLOCK = '/clock'
CLOCK_STEP_NS = 10_000_000


def clock_state(run=subprocess.run):
    """
    Return the clock state to record with a result.

    ``clocks`` is jetperf's status line (``stock`` when nothing is pinned),
    and ``power_mode`` the nvpmodel mode, each ``unknown`` off a Jetson.
    """
    def first_line(command, prefix):
        try:
            out = run(command, capture_output=True, text=True, timeout=20, check=False).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        return next((line[len(prefix):].strip() for line in out.splitlines()
                     if line.startswith(prefix)), None)

    clocks = first_line(['jetperf', 'status'], 'clocks:')
    mode = first_line(['nvpmodel', '-q'], 'NV Power Mode:')
    return {'clocks': clocks or 'unknown', 'power_mode': mode or 'unknown',
            'stock': bool(clocks) and clocks.startswith('stock')}


def summarize(values_ns):
    """Return count, mean and nearest-rank percentiles of durations, in microseconds."""
    ordered = sorted(values_ns)
    count = len(ordered)

    def rank(fraction):
        return ordered[max(0, math.ceil(fraction * count) - 1)] / 1000.0

    if not count:
        return {'n': 0}
    return {'n': count, 'mean_us': sum(ordered) / count / 1000.0, 'p50_us': rank(0.5),
            'p90_us': rank(0.9), 'p99_us': rank(0.99), 'max_us': ordered[-1] / 1000.0}


# core mode


def _decoded_steps(adapter, bag_paths, sim_time, limit):
    runs = []
    fed = 0
    for bag in bag_paths:
        steps = []
        budget = None if limit is None else limit - fed
        for step in parity.replay_events(adapter, bag, sim_time, budget):
            if step[0] == 'feed':
                _, name, msg, stamp = step
                fed += 1
                try:
                    steps.append(('feed', name, adapter.decode(name, msg), stamp))
                except ValueError:
                    # Both nodes skip what their decoder refuses; nothing to time.
                    pass
            else:
                steps.append(step)
        runs.append(steps)
    return runs, fed


def time_cores(adapter, bag_paths, repeats=3, limit=None, sim_time=False,
               clock=time.perf_counter_ns, cpu_clock=time.process_time_ns):
    """
    Time every core call of both implementations on the bags' messages.

    Returns ``{'python': {source: {'wall': [...], 'cpu': [...]}}, 'cpp': ...}``
    in nanoseconds, where a source is an input name or ``tick``, plus the
    number of messages per pass. Each pass starts fresh implementations per
    bag; the first pass warms caches and isn't kept. Each call gets its own
    copy of the input, made before the clock starts.
    """
    runs, messages = _decoded_steps(adapter, bag_paths, sim_time, limit)
    samples = {impl: {} for impl in IMPLEMENTATIONS}
    for repeat in range(repeats + 1):
        for steps in runs:
            impls = {'python': adapter.python(), 'cpp': adapter.cpp()}
            for index, step in enumerate(steps):
                # Alternate who goes first, so neither always meets a warm cache.
                order = IMPLEMENTATIONS if index % 2 == 0 else IMPLEMENTATIONS[::-1]
                for which in order:
                    impl = impls[which]
                    if step[0] == 'tick':
                        source, stamp = 'tick', step[1]
                        cpu0, wall0 = cpu_clock(), clock()
                        impl.tick(stamp)
                    else:
                        _, source, data, stamp = step
                        data = copy.deepcopy(data)
                        cpu0, wall0 = cpu_clock(), clock()
                        impl.feed(source, data, stamp)
                    wall, cpu = clock() - wall0, cpu_clock() - cpu0
                    if repeat:
                        kept = samples[which].setdefault(source, {'wall': [], 'cpu': []})
                        kept['wall'].append(wall)
                        kept['cpu'].append(cpu)
    return samples, messages


def core_report(samples, messages, repeats, bag_paths, clocks):
    """Summarize time_cores' samples as a JSON-ready report."""
    sources = {}
    for impl in IMPLEMENTATIONS:
        for source, kept in samples[impl].items():
            wall = summarize(kept['wall'])
            wall['cpu_mean_us'] = summarize(kept['cpu']).get('mean_us', float('nan'))
            sources.setdefault(source, {})[impl] = wall
    for timings in sources.values():
        python, cpp = timings.get('python', {}), timings.get('cpp', {})
        if python.get('p50_us') and cpp.get('p50_us'):
            timings['speedup_p50'] = python['p50_us'] / cpp['p50_us']
    return {'mode': 'core', 'bags': [str(b) for b in bag_paths], 'messages': messages,
            'repeats': repeats, 'clock_state': clocks, 'sources': sources}


# node mode


def resolve_executable(spec):
    """Return the installed path of ``package/executable``."""
    package, _, executable = spec.partition('/')
    if not executable:
        raise ValueError(f'{spec}: use package/executable')
    try:
        path = pathlib.Path(get_package_prefix(package)) / 'lib' / package / executable
    except PackageNotFoundError:
        raise ValueError(f'{spec}: package {package} is not installed') from None
    if not os.access(path, os.X_OK):
        raise ValueError(f'{spec}: no executable {path}')
    return path


def process_cpu_seconds(pid, proc='/proc'):
    """
    Return a process's CPU time so far, all threads, in seconds.

    The threads' scheduler counters are in nanoseconds; the process's stat
    line, the fallback, counts in ticks (10 ms on jet-sone), too coarse for
    a short replay. A thread that exits between two readings takes its time
    with it from the first; a node's threads live as long as it does.
    """
    tasks = pathlib.Path(proc, str(pid), 'task')
    try:
        total = 0
        counted = 0
        for task in list(tasks.iterdir()):
            try:
                total += int((task / 'schedstat').read_text().split()[0])
                counted += 1
            except FileNotFoundError:
                # The thread exited while we listed them. Falling back would
                # mix tick and nanosecond readings in one difference.
                continue
        if not counted:
            # No thread has the counters (a kernel without schedstats).
            raise FileNotFoundError(f'no schedstat under {tasks}')
        return total / 1e9
    except (OSError, ValueError, IndexError):
        stat = pathlib.Path(proc, str(pid), 'stat').read_text()
        # The command name can hold spaces and parentheses; fields follow the last ')'.
        fields = stat[stat.rindex(')') + 2:].split()
        return (int(fields[11]) + int(fields[12])) / os.sysconf('SC_CLK_TCK')


def peak_rss_mb(pid, proc='/proc'):
    """Return a process's peak resident memory in MiB, or None if unknown."""
    try:
        for line in pathlib.Path(proc, str(pid), 'status').read_text().splitlines():
            if line.startswith('VmHWM:'):
                return int(line.split()[1]) / 1024.0
    except (OSError, ValueError, IndexError):
        pass
    return None


def replay_offsets(stamps, rate):
    """Return when to send each message, in seconds from the first, at ``rate`` x real time."""
    if rate <= 0:
        raise ValueError(f'rate {rate}: must be above 0')
    return [(stamp - stamps[0]) / 1e9 / rate for stamp in stamps]


def on_sim_time(messages, step_ns=CLOCK_STEP_NS):
    """
    Put a sim bag's raw messages on its /clock, for a node with use_sim_time.

    Each message's stamp becomes the latest clock before it, so the replay
    has the car's timing however slowly the sim ran. Of /clock itself it
    keeps one message per ``step_ns``, and the latest one before each input,
    so the node's clock is never behind an input's own stamp. Raises
    ValueError without a /clock message.
    """
    clocks = []
    for topic, data, _ in messages:
        if topic == CLOCK:
            stamp = deserialize_message(data, Clock).clock
            clocks.append((CLOCK, data, stamp.sec * 1_000_000_000 + stamp.nanosec))
    if not clocks:
        raise ValueError(f'no {CLOCK} messages for --sim-time')
    kept = [clocks[0]]
    latest = clocks[0]
    upcoming = iter(clocks)
    for topic, data, _ in messages:
        if topic != CLOCK:
            if latest[2] > kept[-1][2]:
                kept.append(latest)
            kept.append((topic, data, latest[2]))
            continue
        latest = next(upcoming)
        if latest[2] - kept[-1][2] >= step_ns:
            kept.append(latest)
    return kept


@dataclasses.dataclass
class NodeRun:
    """One executable's replay of one bag."""

    inputs: int
    outputs: int
    wall_s: float
    cpu_s: float
    idle_cpu_s: float
    peak_rss_mb: float = None

    @property
    def busy_cpu_s(self):
        """CPU above the node's idle rate, over the replay."""
        return max(0.0, self.cpu_s - self.idle_cpu_s)


class NodeError(RuntimeError):
    """The node under test didn't start, subscribe or stay up."""


def _log_tail(path, lines=20):
    try:
        return '\n'.join(pathlib.Path(path).read_text(errors='replace').splitlines()[-lines:])
    except OSError:
        return ''


def time_node(command, bag, inputs, output=None, rate=1.0, idle_s=2.0, settle_s=2.0,
              startup_s=30.0, sim_time=False):
    """
    Start ``command`` as a node, replay one bag's inputs to it, and measure it.

    ``inputs`` are the bag topics to send; the node must subscribe to them
    (remap with ``-r`` in ``command`` if its names differ). ``output``, a
    topic the node publishes, is counted. With ``sim_time`` the replay also
    sends the bag's /clock and follows it, and ``command`` must set
    use_sim_time. Raises NodeError if the node exits, or never subscribes or
    advertises, with the end of its log.
    """
    topics = [*inputs, CLOCK] if sim_time else list(inputs)
    types, messages = bags.read_raw(bag, topics)
    sent_inputs = sum(topic in inputs for topic, _, _ in messages)
    if not sent_inputs:
        raise ValueError(f'{bag} has no messages on {", ".join(inputs)}')
    if sim_time:
        messages = on_sim_time(messages)
    offsets = replay_offsets([stamp for _, _, stamp in messages], rate)
    log = tempfile.NamedTemporaryFile(prefix='lhr-timing-', suffix='.log', delete=False)
    context = rclpy.Context()
    node = executor = process = None
    arrivals = []

    def spin_until(done, timeout_s, what):
        # Services the output subscription until done(), or the timeout: an
        # error if ``what`` names the wait, the end of the wait otherwise.
        deadline = time.monotonic() + timeout_s
        while not done():
            if process.poll() is not None:
                raise NodeError(f'{command[0]} exited ({process.returncode})'
                                f' {what or "early"}:\n{_log_tail(log.name)}')
            left = deadline - time.monotonic()
            if left <= 0:
                if what:
                    raise NodeError(f'{command[0]} timed out {what}:\n{_log_tail(log.name)}')
                return
            executor.spin_once(timeout_sec=min(left, 0.005))

    def never():
        return False

    # Everything that needs undoing starts inside the try, so a failure at
    # any step still stops the node, shuts ROS down and removes the log.
    try:
        # Not this process's argv: what follows -- there is the node's.
        rclpy.init(args=['lhr_timing'], context=context)
        node = rclpy.create_node('lhr_timing_harness', context=context)
        executor = SingleThreadedExecutor(context=context)
        executor.add_node(node)
        process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT)
        publishers = {}
        for topic in topics:
            publishers[topic] = node.create_publisher(get_message(types[topic]), topic, INPUT_QOS)
        spin_until(lambda: all(p.get_subscription_count() for p in publishers.values()),
                   startup_s, f'before subscribing to all of {", ".join(topics)}')
        if output:
            def advertised():
                return dict(node.get_topic_names_and_types()).get(output)

            spin_until(advertised, startup_s, f'before advertising {output}')
            # Best effort matches a publisher of either reliability.
            subscription = node.create_subscription(
                get_message(advertised()[0]), output,
                lambda _: arrivals.append(time.monotonic()),
                QoSProfile(depth=1000, reliability=ReliabilityPolicy.BEST_EFFORT), raw=True)
            spin_until(lambda: subscription.get_publisher_count(), startup_s,
                       f'before {output} matched')
        pid = process.pid
        cpu0 = process_cpu_seconds(pid)
        idle_start = time.monotonic()
        spin_until(never, idle_s, None)
        idle_rate = (process_cpu_seconds(pid) - cpu0) / (time.monotonic() - idle_start)
        del arrivals[:]

        cpu0 = process_cpu_seconds(pid)
        start = time.monotonic()
        for offset, (topic, data, _) in zip(offsets, messages, strict=True):
            spin_until(never, start + offset - time.monotonic(), None)
            publishers[topic].publish(data)
        sent = time.monotonic()

        def settled():
            last = arrivals[-1] if arrivals else sent
            return time.monotonic() - max(last, sent) >= settle_s

        spin_until(settled, settle_s * 10, None)
        wall = time.monotonic() - start
        if process.poll() is not None:
            raise NodeError(f'{command[0]} exited ({process.returncode}) during the '
                            f'replay:\n{_log_tail(log.name)}')
        return NodeRun(inputs=sent_inputs, outputs=len(arrivals), wall_s=wall,
                       cpu_s=process_cpu_seconds(pid) - cpu0, idle_cpu_s=idle_rate * wall,
                       peak_rss_mb=peak_rss_mb(pid))
    finally:
        if process is not None and process.poll() is None:
            process.send_signal(signal.SIGINT)
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        if node is not None:
            node.destroy_node()
        if context.ok():
            rclpy.shutdown(context=context)
        log.close()
        os.unlink(log.name)


def node_report(runs, bag_paths, output, rate, clocks):
    """Total each implementation's NodeRuns over the bags as a JSON-ready report."""
    impls = {}
    for impl, impl_runs in runs.items():
        inputs = sum(r.inputs for r in impl_runs)
        outputs = sum(r.outputs for r in impl_runs)
        busy = sum(r.busy_cpu_s for r in impl_runs)
        rss = [r.peak_rss_mb for r in impl_runs if r.peak_rss_mb is not None]
        impls[impl] = {
            'inputs': inputs, 'outputs': outputs if output else None,
            'kept': outputs / inputs if output and inputs else None,
            'wall_s': sum(r.wall_s for r in impl_runs),
            'cpu_s': sum(r.cpu_s for r in impl_runs),
            'idle_cpu_s': sum(r.idle_cpu_s for r in impl_runs),
            'busy_cpu_ms_per_input': 1000.0 * busy / inputs if inputs else None,
            'busy_cpu_ms_per_output': 1000.0 * busy / outputs if output and outputs else None,
            'peak_rss_mb': max(rss) if rss else None}
    report = {'mode': 'node', 'bags': [str(b) for b in bag_paths], 'output': output,
              'rate': rate, 'clock_state': clocks, 'implementations': impls}
    python = impls.get('python', {}).get('busy_cpu_ms_per_input')
    cpp = impls.get('cpp', {}).get('busy_cpu_ms_per_input')
    if python and cpp:
        report['cpu_ratio'] = python / cpp
    return report


# reports and the command line


def _clock_line(clocks):
    line = f"clocks {clocks['clocks']}, power mode {clocks['power_mode']}"
    if not clocks['stock']:
        line += ' (not stock: not comparable with stock numbers)'
    return line


def summary(report):
    """Return a report as a few lines for a terminal or a PR."""
    lines = []
    if report['mode'] == 'core':
        lines.append(f"core timing: {report['messages']} messages x {report['repeats']} passes"
                     f" from {len(report['bags'])} bag(s); {_clock_line(report['clock_state'])}")
        for source, timings in sorted(report['sources'].items()):
            for impl in IMPLEMENTATIONS:
                t = timings.get(impl)
                if t and t['n']:
                    lines.append(f"  {source:<12} {impl:<6} p50 {t['p50_us']:9.1f} us"
                                 f"  p90 {t['p90_us']:9.1f}  p99 {t['p99_us']:9.1f}"
                                 f"  max {t['max_us']:9.1f}  cpu mean {t['cpu_mean_us']:9.1f}"
                                 f"  (n {t['n']})")
            if 'speedup_p50' in timings:
                verdict = _ratio(timings['speedup_p50'], 'faster', 'SLOWER')
                lines.append(f'  {source:<12} C++ is {verdict} at p50')
        return '\n'.join(lines)
    lines.append(f"node timing: {len(report['bags'])} bag(s) at {report['rate']:g}x real time;"
                 f" {_clock_line(report['clock_state'])}")
    for impl, r in report['implementations'].items():
        kept = (f", kept {r['outputs']}/{r['inputs']} ({100 * r['kept']:.0f}%)"
                if r['kept'] is not None else f", {r['inputs']} inputs")
        rss = f", peak RSS {r['peak_rss_mb']:.0f} MiB" if r['peak_rss_mb'] else ''
        per_input = r['busy_cpu_ms_per_input']
        lines.append(f'  {impl:<6} {per_input:.2f} ms CPU per input{kept}'
                     f" (CPU {r['cpu_s']:.2f} s, idle {r['idle_cpu_s']:.2f} s){rss}")
    if 'cpu_ratio' in report:
        verdict = _ratio(report['cpu_ratio'], 'less', 'MORE')
        lines.append(f'  C++ uses {verdict} CPU per input')
    return '\n'.join(lines)


def _ratio(python_over_cpp, better, worse):
    # A port that got slower has to read as one, not as "0.1x faster".
    if python_over_cpp >= 1.0:
        return f'{python_over_cpp:.1f}x {better}'
    return f'{1.0 / python_over_cpp:.1f}x {worse}'


def _common(parser):
    parser.add_argument('--bag', action='append', required=True,
                        help='a bag directory or .mcap file; repeat for more bags')
    parser.add_argument('--report', help='also write the full report here as JSON')


def _parse_args(argv):
    parser = argparse.ArgumentParser(
        prog='timing', description="Time a port's Python and C++ versions on recorded "
                                   'data, per message (ADR-020).')
    modes = parser.add_subparsers(dest='mode', required=True)
    core = modes.add_parser('core', help='time each core call through the parity adapter')
    _common(core)
    core.add_argument('--adapter', required=True, help='the port adapter, as module:Class')
    core.add_argument('--params', help="YAML of the node's parameters")
    core.add_argument('--topic', action='append', default=[], metavar='NAME=TOPIC',
                      help='read input NAME from TOPIC instead of the adapter default')
    core.add_argument('--repeats', type=int, default=3,
                      help='passes kept after the warm-up pass (default 3)')
    core.add_argument('--limit', type=int, help='use only this many messages')
    core.add_argument('--sim-time', action='store_true', help="use the bag's /clock as time")
    node = modes.add_parser(
        'node', help='replay to each executable and measure its CPU',
        epilog='Arguments after -- go to both nodes, such as -r points:=/lhr/lidar/points.')
    _common(node)
    node.add_argument('--python', required=True, metavar='PACKAGE/EXECUTABLE',
                      help='the Python node')
    node.add_argument('--cpp', required=True, metavar='PACKAGE/EXECUTABLE',
                      help='the C++ node')
    node.add_argument('--input', action='append', required=True, metavar='TOPIC',
                      help='a bag topic to replay to the node; repeat for more')
    node.add_argument('--output', metavar='TOPIC', help='a topic the node publishes, to count')
    node.add_argument('--rate', type=float, default=1.0,
                      help='replay speed, times real time (default 1)')
    node.add_argument('--sim-time', action='store_true',
                      help="replay on the bag's /clock, with use_sim_time set on both nodes")
    node_args = []
    if '--' in argv:
        split = argv.index('--')
        argv, node_args = argv[:split], argv[split + 1:]
    args = parser.parse_args(argv)
    args.node_args = node_args
    return args


def _run_core(args):
    adapter_class = parity.load_adapter(args.adapter)
    adapter = adapter_class(
        parity.load_params(args.params, getattr(adapter_class, 'node_name', None)))
    inputs = dict(adapter.inputs)
    for override in args.topic:
        name, _, topic = override.partition('=')
        if name not in inputs or not topic:
            raise ValueError(f'--topic {override}: inputs are {", ".join(inputs)}')
        inputs[name] = topic
    adapter.inputs = inputs
    if args.repeats < 1:
        raise ValueError(f'--repeats {args.repeats}: keep at least one pass')
    samples, messages = time_cores(adapter, args.bag, args.repeats, args.limit, args.sim_time)
    if not messages:
        raise ValueError('no messages to time')
    return core_report(samples, messages, args.repeats, args.bag, clock_state())


def _node_command(executable, args):
    sim_time = ['-p', 'use_sim_time:=true'] if args.sim_time else []
    return [str(resolve_executable(executable)), '--ros-args', *sim_time, *args.node_args]


def _run_node(args):
    if args.sim_time and CLOCK in args.input:
        raise ValueError(f'--sim-time replays {CLOCK} itself, so leave it out of --input')
    commands = {'python': _node_command(args.python, args),
                'cpp': _node_command(args.cpp, args)}
    clocks = clock_state()
    runs = {impl: [] for impl in IMPLEMENTATIONS}
    for bag in args.bag:
        for impl in IMPLEMENTATIONS:
            runs[impl].append(time_node(commands[impl], bag, args.input, args.output, args.rate,
                                        sim_time=args.sim_time))
    return node_report(runs, args.bag, args.output, args.rate, clocks)


def main(argv=None):
    """Run the timing command line; return its exit code."""
    args = _parse_args(sys.argv[1:] if argv is None else list(argv))
    try:
        report = _run_core(args) if args.mode == 'core' else _run_node(args)
    # rosbag2 raises RuntimeError for a bag it can't open.
    except (ValueError, ImportError, AttributeError, OSError, RuntimeError) as error:
        print(f'timing: {error}', file=sys.stderr)
        return 2
    except Exception:  # noqa: BLE001 - a crash in a core or adapter still exits 2, with its trace
        traceback.print_exc()
        return 2
    print(summary(report))
    if args.report:
        pathlib.Path(args.report).write_text(json.dumps(report, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())

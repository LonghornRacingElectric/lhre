"""
The timing harness, on fake clocks, fake /proc files and fake adapters.

Nothing here measures real time: the core cases advance a fake clock by a set
cost per call, so every number is exact. Node mode's replay needs DDS
between processes, which no autonomy test waits on; its pieces are tested
here, and the whole of it on jet-sone (lhr_cpp README).
"""

import json
import os
import subprocess
import tempfile

from builtin_interfaces.msg import Time
from lhr_cpp import bags, timing
import pytest
from rclpy.qos import (
    DurabilityPolicy, LivelinessPolicy, qos_check_compatible, QoSCompatibility, QoSProfile,
    ReliabilityPolicy)
from rosgraph_msgs.msg import Clock
from std_msgs.msg import Float64

MS = 1_000_000
US = 1_000


class FakeClock:
    """A clock that moves only when an implementation says it spent time."""

    def __init__(self):
        self.now = 0

    def __call__(self):
        return self.now


class _Costly:
    def __init__(self, clock, cost_ns, calls):
        self.clock, self.cost, self.calls = clock, cost_ns, calls

    def feed(self, name, data, stamp_ns):
        self.calls.append(('feed', stamp_ns))
        data.append('fed')
        self.clock.now += self.cost
        return None

    def tick(self, stamp_ns):
        self.calls.append(('tick', stamp_ns))
        self.clock.now += self.cost // 10
        return None


class Costly:
    """The core costs 100 us a message, unless told otherwise, and a tenth of that a tick."""

    inputs = {'value': '/value'}

    def __init__(self, clock, tick_period_ns=None, cost_ns=100 * US):
        self.clock = clock
        self.cost_ns = cost_ns
        self.tick_period_ns = tick_period_ns
        self.calls = []

    def decode(self, name, msg):
        # A list the core appends to, to show each call gets its own copy.
        return [msg.data]

    def core(self):
        return _Costly(self.clock, self.cost_ns, self.calls)


def _bag(path, count, topic='/value'):
    bags.write_messages(path, [(topic, Float64(data=float(i)), 10**9 + i * 50 * MS)
                               for i in range(count)])
    return path


# summarize and clock_state


def test_summarize_uses_nearest_rank_percentiles():
    stats = timing.summarize([i * US for i in range(1, 101)])
    assert stats == {'n': 100, 'mean_us': 50.5, 'p50_us': 50.0, 'p90_us': 90.0,
                     'p99_us': 99.0, 'max_us': 100.0}
    assert timing.summarize([7 * US])['p99_us'] == 7.0
    assert timing.summarize([]) == {'n': 0}


def _fake_run(outputs):
    def run(command, **kwargs):
        out = outputs.get(command[0])
        if isinstance(out, Exception):
            raise out
        return subprocess.CompletedProcess(command, 0, stdout=out or '', stderr='')
    return run


def test_clock_state_reads_jetperf_and_nvpmodel():
    state = timing.clock_state(_fake_run({
        'jetperf': 'clocks: stock (power mode 0000)\n  floors: GPU 306 MHz, CPU0 729 MHz\n',
        'nvpmodel': 'NV Power Mode: MAXN\n0\n'}))
    assert state == {'clocks': 'stock (power mode 0000)', 'power_mode': 'MAXN', 'stock': True}


def test_clock_state_flags_pinned_clocks():
    state = timing.clock_state(_fake_run({'jetperf': 'clocks: full (power mode 0000)\n',
                                          'nvpmodel': 'NV Power Mode: 30W\n'}))
    assert state['clocks'] == 'full (power mode 0000)' and not state['stock']


def test_clock_state_off_a_jetson_is_unknown_not_stock():
    state = timing.clock_state(_fake_run({'jetperf': FileNotFoundError('jetperf'),
                                          'nvpmodel': FileNotFoundError('nvpmodel')}))
    assert state == {'clocks': 'unknown', 'power_mode': 'unknown', 'stock': False}


# core mode


def test_core_mode_times_each_call_and_drops_the_warm_up(tmp_path):
    clock = FakeClock()
    adapter = Costly(clock)
    samples, messages = timing.time_core(adapter, [_bag(tmp_path / 'b', 10)], repeats=3,
                                         clock=clock, cpu_clock=clock)
    assert messages == 10
    assert samples['value']['wall'] == [100 * US] * 30
    assert samples['value']['cpu'] == [100 * US] * 30
    # Four passes ran (one warm-up), each with one call per message.
    assert len(adapter.calls) == 10 * 4


def test_core_mode_gives_each_call_its_own_input(tmp_path):
    clock = FakeClock()
    seen = []

    class Recording(Costly):
        def decode(self, name, msg):
            data = super().decode(name, msg)
            seen.append(data)
            return data

    timing.time_core(Recording(clock), [_bag(tmp_path / 'b', 3)], repeats=2, clock=clock,
                     cpu_clock=clock)
    # The core appended to copies; the decoded inputs are untouched.
    assert all(len(data) == 1 for data in seen)


def test_core_mode_times_timer_ticks_as_their_own_source(tmp_path):
    clock = FakeClock()
    adapter = Costly(clock, tick_period_ns=100 * MS)
    samples, _ = timing.time_core(adapter, [_bag(tmp_path / 'b', 10)], repeats=1,
                                  clock=clock, cpu_clock=clock)
    # Messages every 50 ms for 450 ms: ticks at 100, 200, 300 and 400 ms.
    assert samples['tick']['wall'] == [10 * US] * 4


def test_core_mode_limit_spans_bags(tmp_path):
    clock = FakeClock()
    bag_paths = [_bag(tmp_path / 'a', 5), _bag(tmp_path / 'b', 5)]
    samples, messages = timing.time_core(Costly(clock), bag_paths, repeats=1, limit=7,
                                         clock=clock, cpu_clock=clock)
    assert messages == 7 and len(samples['value']['wall']) == 7


def test_core_mode_leaves_out_messages_the_decoder_refuses(tmp_path):
    class Picky(Costly):
        def decode(self, name, msg):
            if msg.data % 2:
                raise ValueError('odd')
            return super().decode(name, msg)

    clock = FakeClock()
    samples, messages = timing.time_core(Picky(clock), [_bag(tmp_path / 'b', 6)], repeats=2,
                                         clock=clock, cpu_clock=clock)
    assert messages == 6 and len(samples['value']['wall']) == 3 * 2


@pytest.mark.parametrize('durability', [DurabilityPolicy.VOLATILE,
                                        DurabilityPolicy.TRANSIENT_LOCAL])
@pytest.mark.parametrize('reliability', [ReliabilityPolicy.RELIABLE,
                                         ReliabilityPolicy.BEST_EFFORT])
def test_node_mode_inputs_reach_any_subscription(durability, reliability):
    # safety_node takes the cone map transient-local, as the planner does; a
    # volatile replay never reached it (12/4 on jet-sone).
    wanted = QoSProfile(depth=1, durability=durability, reliability=reliability,
                        liveliness=LivelinessPolicy.AUTOMATIC)
    compatibility, reason = qos_check_compatible(timing.INPUT_QOS, wanted)
    assert compatibility == QoSCompatibility.OK, reason


def test_node_mode_cleans_up_when_the_node_cannot_start(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, 'tempdir', str(tmp_path))
    bag = _bag(tmp_path / 'b', 2)
    with pytest.raises(OSError):
        timing.time_node([str(tmp_path / 'no_such_node')], bag, ['/value'])
    assert list(tmp_path.glob('lhr-timing-*.log')) == []


STOCK = {'clocks': 'stock (power mode 0000)', 'power_mode': 'MAXN', 'stock': True}


def test_core_report_gives_percentiles_and_speedup(tmp_path):
    bag = _bag(tmp_path / 'b', 10)

    def report(cost_ns, baseline=None):
        clock = FakeClock()
        samples, messages = timing.time_core(Costly(clock, cost_ns=cost_ns), [bag], repeats=2,
                                             clock=clock, cpu_clock=clock)
        return timing.core_report(samples, messages, 2, ['b'], STOCK, baseline)

    before = report(500 * US)
    after = report(100 * US, before)
    assert before['sources']['value']['p50_us'] == 500.0
    value = after['sources']['value']
    assert value['p99_us'] == 100.0
    assert value['cpu_mean_us'] == 100.0 and value['speedup_p50'] == 5.0
    text = timing.summary(after)
    assert 'clocks stock (power mode 0000), power mode MAXN' in text
    assert '5.0x faster than the baseline at p50' in text and 'not stock' not in text
    assert 'baseline' not in timing.summary(before)


# node mode pieces


def test_process_cpu_sums_every_thread_in_nanoseconds(tmp_path):
    for tid, ns in (('41', 250_000_000), ('42', 750_000_123)):
        task = tmp_path / '41' / 'task' / tid
        task.mkdir(parents=True)
        (task / 'schedstat').write_text(f'{ns} 999 12\n')
    assert timing.process_cpu_seconds(41, proc=tmp_path) == pytest.approx(1.000000123)


def test_process_cpu_skips_a_thread_that_exits_mid_read(tmp_path):
    # Thread 42 is listed but its schedstat is gone: skip it, don't drop to
    # the tick-based stat line (there's none here, so a fallback would raise).
    alive = tmp_path / '41' / 'task' / '41'
    alive.mkdir(parents=True)
    (alive / 'schedstat').write_text('300000000 1 1\n')
    (tmp_path / '41' / 'task' / '42').mkdir()
    assert timing.process_cpu_seconds(41, proc=tmp_path) == pytest.approx(0.3)


def test_process_cpu_without_any_schedstat_uses_the_stat_line(tmp_path):
    # A kernel without schedstats: threads listed, no counters. Not 0 CPU.
    (tmp_path / '8' / 'task' / '8').mkdir(parents=True)
    fields = ' '.join(str(x) for x in [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 30, 20, 0, 0, 20])
    (tmp_path / '8' / 'stat').write_text(f'8 (node) S {fields}\n')
    assert timing.process_cpu_seconds(8, proc=tmp_path) == 50 / os.sysconf('SC_CLK_TCK')


def test_process_cpu_falls_back_to_the_stat_line(tmp_path):
    (tmp_path / '7').mkdir()
    fields = ' '.join(str(x) for x in [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 150, 50, 0, 0, 20])
    (tmp_path / '7' / 'stat').write_text(f'7 (my (odd) node) S {fields}\n')
    assert timing.process_cpu_seconds(7, proc=tmp_path) == 200 / os.sysconf('SC_CLK_TCK')


def test_peak_rss_reads_vmhwm(tmp_path):
    (tmp_path / '9').mkdir()
    (tmp_path / '9' / 'status').write_text('Name:\tnode\nVmHWM:\t    2048 kB\nVmRSS:\t 1 kB\n')
    assert timing.peak_rss_mb(9, proc=tmp_path) == 2.0
    assert timing.peak_rss_mb(10, proc=tmp_path) is None


def test_replay_offsets_follow_record_time_at_the_rate():
    stamps = [10 * 10**9, 10 * 10**9 + 500 * MS, 12 * 10**9]
    assert timing.replay_offsets(stamps, 1.0) == [0.0, 0.5, 2.0]
    assert timing.replay_offsets(stamps, 2.0) == [0.0, 0.25, 1.0]
    with pytest.raises(ValueError):
        timing.replay_offsets(stamps, 0.0)


def _sim_bag(path, events):
    """Write a sim at a tenth of real time: ('clock', ms) and ('value', ms) in order."""
    messages = []
    for name, sim_ms in events:
        message = Float64(data=float(sim_ms))
        if name == 'clock':
            message = Clock(clock=Time(sec=sim_ms // 1000, nanosec=sim_ms % 1000 * MS))
        messages.append((f'/{name}', message, 10**15 + 10 * sim_ms * MS))
    bags.write_messages(path, messages)
    return path


def test_sim_time_replay_follows_the_bag_clock_and_thins_it(tmp_path):
    bag = _sim_bag(tmp_path / 'b', [
        ('value', 10_000), *[('clock', ms) for ms in range(10_000, 10_026)], ('value', 10_026),
        ('clock', 10_027), ('clock', 10_040)])
    _, messages = bags.read_raw(bag, ['/value', '/clock'])
    replay = [(topic, stamp // MS) for topic, _, stamp in timing.on_sim_time(messages)]
    assert replay == [
        # The value before the first clock goes out with it.
        ('/clock', 10_000), ('/value', 10_000), ('/clock', 10_010), ('/clock', 10_020),
        # The node's clock is current when a value arrives.
        ('/clock', 10_025), ('/value', 10_025), ('/clock', 10_040)]
    stamps = [stamp for _, _, stamp in timing.on_sim_time(messages)]
    # The bag took 0.4 s to record 0.04 s of sim. The replay takes 0.04 s.
    assert timing.replay_offsets(stamps, 1.0)[-1] == pytest.approx(0.04)


def test_sim_time_replay_needs_a_clock(tmp_path):
    bag = _sim_bag(tmp_path / 'b', [('value', 10)])
    _, messages = bags.read_raw(bag, ['/value'])
    with pytest.raises(ValueError, match='/clock'):
        timing.on_sim_time(messages)


def test_resolve_executable_finds_installed_ones_only():
    assert timing.resolve_executable('lhr_cpp/parity').name == 'parity'
    for spec in ('lhr_cpp', 'no_such_package_here/x', 'lhr_cpp/no_such_executable'):
        with pytest.raises(ValueError):
            timing.resolve_executable(spec)


def test_node_report_totals_bags_and_subtracts_idle():
    clocks = {'clocks': 'full (power mode 0000)', 'power_mode': 'MAXN', 'stock': False}
    before = timing.node_report([timing.NodeRun(100, 100, 10.0, 1.2, 0.2, 80.0),
                                 timing.NodeRun(100, 90, 10.0, 1.3, 0.3, 90.0)],
                                ['a', 'b'], '/count', 1.0, clocks)
    after = timing.node_report([timing.NodeRun(100, 100, 10.0, 0.15, 0.05, 20.0),
                                timing.NodeRun(100, 100, 10.0, 0.15, 0.05, 21.0)],
                               ['a', 'b'], '/count', 1.0, clocks, before)
    assert before['node']['busy_cpu_ms_per_input'] == pytest.approx(10.0)
    assert before['node']['kept'] == pytest.approx(0.95)
    assert before['node']['peak_rss_mb'] == 90.0
    assert after['node']['busy_cpu_ms_per_input'] == pytest.approx(1.0)
    assert after['node']['cpu_ratio'] == pytest.approx(10.0)
    assert 'kept 190/200 (95%)' in timing.summary(before)
    text = timing.summary(after)
    assert '10.0x less CPU per input than the baseline' in text and 'not stock' in text


def test_a_slower_change_reads_as_slower():
    report = {'mode': 'core', 'messages': 1, 'repeats': 1, 'bags': ['b'], 'clock_state': STOCK,
              'sources': {'points': {'speedup_p50': 0.25}}}
    assert '4.0x SLOWER than the baseline at p50' in timing.summary(report)
    before = timing.node_report([timing.NodeRun(10, 10, 1.0, 0.1, 0.0)], ['b'], '/count', 1.0,
                                STOCK)
    after = timing.node_report([timing.NodeRun(10, 10, 1.0, 0.5, 0.0)], ['b'], '/count', 1.0,
                               STOCK, before)
    assert '5.0x MORE CPU per input than the baseline' in timing.summary(after)


def test_node_report_without_an_output_counts_inputs_only():
    clocks = {'clocks': 'unknown', 'power_mode': 'unknown', 'stock': False}
    report = timing.node_report([timing.NodeRun(50, 0, 5.0, 0.5, 0.0)], ['a'], None, 1.0, clocks)
    assert report['node']['kept'] is None
    assert '50 inputs' in timing.summary(report)


def test_idle_cpu_never_makes_busy_cpu_negative():
    assert timing.NodeRun(10, 10, 1.0, 0.1, 0.3).busy_cpu_s == 0.0


# the command line


@pytest.fixture
def stock(monkeypatch):
    monkeypatch.setattr(timing, 'clock_state', lambda: STOCK)


def test_core_command_line_prints_and_writes_a_report(tmp_path, capsys, stock):
    bag = _bag(tmp_path / 'b', 5)
    out = tmp_path / 'timing.json'
    code = timing.main(['core', '--adapter', 'parity_fakes:Doubling', '--bag', str(bag),
                        '--repeats', '2', '--report', str(out)])
    assert code == 0, capsys.readouterr().err
    text = capsys.readouterr().out
    assert text.startswith('core timing: 5 messages x 2 passes')
    report = json.loads(out.read_text())
    assert report['sources']['value']['n'] == 10
    assert report['clock_state']['stock'] is True


def test_command_line_compares_with_an_earlier_report(tmp_path, capsys, monkeypatch, stock):
    bag = _bag(tmp_path / 'b', 5)
    before = tmp_path / 'before.json'
    command = ['core', '--adapter', 'parity_fakes:Doubling', '--bag', str(bag)]
    assert timing.main([*command, '--report', str(before)]) == 0
    assert 'baseline' not in capsys.readouterr().out
    assert timing.main([*command, '--baseline', str(before)]) == 0
    assert 'than the baseline at p50' in capsys.readouterr().out
    # Pinned and stock runs, and the two modes, say nothing about each other.
    monkeypatch.setattr(timing, 'clock_state', lambda: {**STOCK, 'stock': False})
    assert timing.main([*command, '--baseline', str(before)]) == 2
    assert 'not comparable' in capsys.readouterr().err
    with pytest.raises(ValueError, match='not a report of node mode'):
        timing.load_baseline(before, 'node', STOCK)


def test_node_command_line_passes_what_follows_the_separator_to_the_node():
    args = timing._parse_args(['node', '--node', 'p/a', '--bag', 'x', '--input', '/points',
                               '--', '-r', 'points:=/points'])
    assert args.node_args == ['-r', 'points:=/points'] and args.input == ['/points']
    assert args.sim_time is False


def test_sim_time_reaches_the_node_and_the_replay(tmp_path, monkeypatch, stock):
    calls = []

    def fake_time_node(command, bag, inputs, output, rate, sim_time):
        calls.append((command[1:], inputs, sim_time))
        return timing.NodeRun(1, 1, 1.0, 0.1, 0.0)

    monkeypatch.setattr(timing, 'time_node', fake_time_node)
    monkeypatch.setattr(timing, 'resolve_executable', lambda spec: spec)
    command = ['node', '--node', 'p/a', '--bag', 'x', '--input', '/points']
    assert timing.main([*command, '--sim-time', '--', '-r', 'points:=/points']) == 0
    use_sim_time = ['--ros-args', '-p', 'use_sim_time:=true', '-r', 'points:=/points']
    assert calls == [(use_sim_time, ['/points'], True)]
    del calls[:]
    assert timing.main(command) == 0
    assert calls == [(['--ros-args'], ['/points'], False)]
    # The replay sends /clock itself, so an input would send it twice.
    assert timing.main([*command, '--input', '/clock', '--sim-time']) == 2


def test_command_line_errors_exit_2_before_starting_anything(tmp_path, capsys, stock):
    bag = _bag(tmp_path / 'b', 2)
    assert timing.main(['core', '--adapter', 'parity_fakes', '--bag', str(bag)]) == 2
    assert timing.main(['core', '--adapter', 'parity_fakes:Doubling', '--bag', str(bag),
                        '--repeats', '0']) == 2
    assert timing.main(['node', '--node', 'lhr_cpp/nope', '--bag', str(bag),
                        '--input', '/value']) == 2
    assert timing.main(['core', '--adapter', 'parity_fakes:Doubling',
                        '--bag', str(tmp_path / 'no_such_bag.mcap')]) == 2
    assert capsys.readouterr().err.count('timing:') == 4

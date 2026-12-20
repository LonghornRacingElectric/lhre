"""The parity harness compares lockstep replays field by field and fails loudly."""

import json

from builtin_interfaces.msg import Time
from lhr_cpp import bags, parity
import numpy as np
import parity_fakes
import pytest
from rosgraph_msgs.msg import Clock
from std_msgs.msg import Float64

MS = 1_000_000


def _bag(path, values, start_ns=1_000 * MS, step_ns=50 * MS, topic='/value'):
    messages = [(topic, Float64(data=v), start_ns + i * step_ns) for i, v in enumerate(values)]
    bags.write_messages(path, messages)
    return path


# compare() on single outputs


def test_identical_nested_outputs_match():
    out = {'cones': [{'x': 1.0, 'y': -2.5, 'id': 3}], 'ok': True, 'label': 'a'}
    assert parity.compare(out, {'cones': [{'x': 1.0, 'y': -2.5, 'id': 3}], 'ok': True,
                                'label': 'a'}) == []


def test_floats_are_exact_by_default():
    problems = parity.compare({'x': 1.0}, {'x': 1.0 + 1e-12})
    assert [p[0] for p in problems] == ['x']


def test_field_tolerances_take_the_longest_matching_path():
    tolerances = parity.Tolerances.from_dict({
        'default': {'abs': 0.0},
        'fields': {'cones': {'abs': 1e-3}, 'cones[*].y': {'abs': 1e-9}}})
    assert parity.compare({'cones': [{'x': 1.0, 'y': 2.0}]},
                          {'cones': [{'x': 1.0005, 'y': 2.0}]}, tolerances) == []
    problems = parity.compare({'cones': [{'x': 1.0, 'y': 2.0}]},
                              {'cones': [{'x': 1.0, 'y': 2.0005}]}, tolerances)
    assert [p[0] for p in problems] == ['cones[0].y']


def test_relative_tolerance_scales_with_the_python_value():
    tolerances = parity.Tolerances(parity.Tolerance(relative=1e-6))
    assert parity.compare(1e6, 1e6 + 0.5, tolerances) == []
    assert parity.compare(1.0, 1.0 + 0.5, tolerances) != []


@pytest.mark.parametrize('python, cpp, detail', [
    ([1, 2, 3], [1, 2], 'length 3 in Python, 2 in C++'),
    ({'a': 1}, {'b': 1}, 'keys differ'),
    (3, 4, 'integers differ'),
    ('left', 'right', 'values differ'),
    (True, 1, 'values differ'),
    (None, 0.0, 'values differ'),
])
def test_structural_differences_are_reported(python, cpp, detail):
    problems = parity.compare(python, cpp)
    assert len(problems) == 1 and detail in problems[0][1]


def test_nan_matches_only_nan():
    assert parity.compare(float('nan'), float('nan')) == []
    assert parity.compare(float('nan'), 0.0) != []


def test_arrays_compare_by_shape_then_elementwise():
    tolerances = parity.Tolerances(parity.Tolerance(absolute=1e-6))
    a = np.arange(6, dtype=np.float32).reshape(2, 3)
    assert parity.compare(a, a.astype(np.float64) + 1e-7, tolerances) == []
    assert 'shape' in parity.compare(a, a.ravel())[0][1]
    off = a.copy()
    off[1, 2] += 1.0
    problems = parity.compare(a, off, tolerances)
    assert problems[0][0] == '[1, 2]' and '1 of 6 elements' in problems[0][1]


def test_numpy_scalars_compare_as_numbers():
    assert parity.compare(np.float32(0.5), 0.5) == []
    assert parity.compare(np.int64(7), 7) == []


def test_numpy_bools_and_strings_compare_by_value():
    # A Python core gives NumPy's bool and str where a binding gives Python's.
    assert parity.compare({'ok': np.bool_(True), 'label': np.str_('cone')},
                          {'ok': True, 'label': 'cone'}) == []
    assert [p[0] for p in parity.compare({'ok': np.bool_(True)}, {'ok': False})] == ['ok']
    assert [p[0] for p in parity.compare(np.str_('cone'), 'gate')] == ['(output)']


def test_tolerance_files_reject_unknown_keys():
    with pytest.raises(ValueError):
        parity.Tolerances.from_dict({'default': {'absolute': 1.0}})
    with pytest.raises(ValueError):
        parity.Tolerances.from_dict({'field': {}})


# run() over bags


def test_matching_implementations_pass(tmp_path):
    bag = _bag(tmp_path / 'bag', [0.1 * i for i in range(20)])
    report = parity.run(parity_fakes.Doubling({}), [bag])
    assert report.passed
    assert (report.messages, report.outputs, report.mismatched) == (20, 20, 0)
    assert report.max_error == {'value': 0.0}


def test_a_drifting_port_fails_and_points_at_the_field(tmp_path):
    bag = _bag(tmp_path / 'bag', [1.0, 2.0, 3.0])
    report = parity.run(parity_fakes.Doubling({'offset': 1e-4}), [bag])
    assert not report.passed and report.mismatched == 3
    assert report.problems[0]['path'] == 'value'
    assert report.max_error['value'] == pytest.approx(1e-4)


def test_tolerance_absorbs_a_small_drift(tmp_path):
    bag = _bag(tmp_path / 'bag', [1.0, 2.0, 3.0])
    tolerances = parity.Tolerances.from_dict({'fields': {'value': {'abs': 1e-3}}})
    assert parity.run(parity_fakes.Doubling({'offset': 1e-4}), [bag], tolerances).passed


def test_a_message_the_decoder_refuses_is_skipped_not_fatal(tmp_path):
    bag = _bag(tmp_path / 'bag', [1.0, -1.0, 2.0, -3.0, 4.0])
    report = parity.run(parity_fakes.Picky({}), [bag])
    assert report.passed
    assert (report.messages, report.outputs, report.skipped) == (5, 3, 2)
    assert report.skips[0]['reason'] == 'negative value -1.0'
    assert report.skips[0]['stamp_ns'] == 1_050 * MS
    assert '2 messages skipped' in report.summary()


def test_an_output_only_one_side_produces_is_a_mismatch(tmp_path):
    bag = _bag(tmp_path / 'bag', [1.0] * 6)
    report = parity.run(parity_fakes.Doubling({'skip_every': 3}), [bag])
    assert report.mismatched == 2
    assert report.problems[0]['detail'] == 'only Python produced an output'


def test_timer_ticks_land_at_the_same_simulated_times(tmp_path):
    # Messages every 50 ms from t = 1 s; the first tick is 100 ms after the
    # first message, then every 100 ms up to the last message at 1.45 s.
    bag = _bag(tmp_path / 'bag', [1.0] * 10)
    adapter = parity_fakes.Ticking({})
    report = parity.run(adapter, [bag])
    expected = [1_100 * MS, 1_200 * MS, 1_300 * MS, 1_400 * MS]
    assert [impl.ticks for impl in adapter.made] == [expected, expected]
    assert report.passed and report.ticks == 4 and report.outputs == 4


def test_a_tick_sees_only_messages_recorded_before_it(tmp_path):
    bag = _bag(tmp_path / 'bag', [1.0] * 10)
    adapter = parity_fakes.Ticking({})
    parity.run(adapter, [bag])
    # The tick at 1.1 s follows the messages at 1.0 and 1.05 s and precedes
    # the one recorded at 1.1 s itself, as a timer due then would.
    assert adapter.made[0].totals_at_ticks == [2.0, 4.0, 6.0, 8.0]
    report = parity.run(parity_fakes.Ticking({'scale': 2.0}), [bag])
    assert report.problems[0]['source'] == 'tick'


def _sim_bag(path):
    # The sim runs at twice real time: /clock advances 20 ms of sim time
    # per 10 ms of record time. Values come 5 ms (record) after every
    # fourth clock, so their record times say nothing about sim time.
    record0 = 5_000 * MS
    messages = []
    for k in range(30):
        sim = k * 20 * MS
        messages.append(('/clock', Clock(clock=Time(sec=sim // 10**9, nanosec=sim % 10**9)),
                         record0 + k * 10 * MS))
        if k % 4 == 1:
            messages.append(('/value', Float64(data=1.0), record0 + k * 10 * MS + 5 * MS))
    bags.write_messages(path, messages)
    return path


def test_sim_time_stamps_messages_with_the_latest_clock(tmp_path):
    adapter = parity_fakes.Doubling({})
    report = parity.run(adapter, [_sim_bag(tmp_path / 'bag')], sim_time=True)
    assert report.passed and report.messages == 8
    expected = [k * 20 * MS for k in range(30) if k % 4 == 1]
    assert [impl.stamps for impl in adapter.made] == [expected, expected]


def test_sim_time_ticks_as_the_clock_passes_each_deadline(tmp_path):
    adapter = parity_fakes.Ticking({})
    report = parity.run(adapter, [_sim_bag(tmp_path / 'bag')], sim_time=True)
    # First clock at 0, so ticks at 100, 200, ..., 500 ms of sim time; the
    # last clock is 580 ms.
    expected = [100 * MS, 200 * MS, 300 * MS, 400 * MS, 500 * MS]
    assert [impl.ticks for impl in adapter.made] == [expected, expected]
    # Values arrive at sim 20, 100, 180, 260, ... ms; the tick at 100 ms runs
    # when the clock reaches 100 ms, before the value stamped 100 ms.
    assert adapter.made[0].totals_at_ticks == [1.0, 3.0, 4.0, 5.0, 6.0]
    assert report.passed and report.ticks == 5


def test_sim_time_needs_a_clock_in_the_bag(tmp_path):
    bag = _bag(tmp_path / 'bag', [1.0])
    with pytest.raises(ValueError, match='/clock'):
        parity.run(parity_fakes.Doubling({}), [bag], sim_time=True)


def test_each_bag_starts_fresh_implementations(tmp_path):
    first = _bag(tmp_path / 'a', [1.0, 2.0])
    second = _bag(tmp_path / 'b', [3.0])
    report = parity.run(parity_fakes.Doubling({}), [first, second])
    assert report.passed and report.messages == 3


def test_a_missing_topic_is_an_error_not_a_pass(tmp_path):
    bag = _bag(tmp_path / 'bag', [1.0], topic='/elsewhere')
    with pytest.raises(ValueError, match='/value'):
        parity.run(parity_fakes.Doubling({}), [bag])


def test_a_bag_may_lack_only_an_optional_input(tmp_path):
    class Optional(parity_fakes.Doubling):
        inputs = {'value': '/value', 'extra': '/extra'}
        optional_inputs = ('extra',)

    both = tmp_path / 'both'
    bags.write_messages(both, [('/value', Float64(data=1.0), 1_000 * MS),
                               ('/extra', Float64(data=2.0), 1_050 * MS)])
    assert parity.run(Optional({}), [both]).messages == 2
    report = parity.run(Optional({}), [_bag(tmp_path / 'value', [1.0, 2.0, 3.0])])
    assert report.passed and report.messages == 3
    with pytest.raises(ValueError, match='/value'):
        parity.run(Optional({}), [_bag(tmp_path / 'extra', [1.0], topic='/extra')])


def test_a_bag_with_no_requested_topic_raises(tmp_path):
    class AllOptional(parity_fakes.Doubling):
        optional_inputs = ('value',)

    with pytest.raises(ValueError, match='none of the requested topics'):
        parity.run(AllOptional({}), [_bag(tmp_path / 'other', [1.0], topic='/other')])


def test_nothing_compared_does_not_pass(tmp_path):
    bag = _bag(tmp_path / 'bag', [1.0, 2.0])
    report = parity.run(parity_fakes.Ticking({}), [bag], limit=1)
    assert report.outputs == 0 and not report.passed


def test_limit_caps_the_messages_read(tmp_path):
    bag = _bag(tmp_path / 'bag', [1.0] * 10)
    assert parity.run(parity_fakes.Doubling({}), [bag], limit=4).messages == 4


# The command line


def test_command_line_passes_and_writes_a_report(tmp_path, capsys):
    bag = _bag(tmp_path / 'bag', [1.0, 2.0])
    report_path = tmp_path / 'report.json'
    code = parity.main(['--adapter', 'parity_fakes:Doubling', '--bag', str(bag),
                        '--report', str(report_path)])
    assert code == 0 and capsys.readouterr().out.startswith('PASS')
    assert json.loads(report_path.read_text())['passed'] is True


def test_command_line_takes_ros_parameter_files_and_topic_overrides(tmp_path, capsys):
    bag = _bag(tmp_path / 'bag', [1.0, 2.0], topic='/recorded/value')
    params = tmp_path / 'params.yaml'
    params.write_text('range_count:\n  ros__parameters:\n    offset: 0.5\n')
    code = parity.main(['--adapter', 'parity_fakes:Doubling', '--bag', str(bag),
                        '--params', str(params), '--topic', 'value=/recorded/value'])
    assert code == 1 and capsys.readouterr().out.startswith('FAIL')


def test_command_line_sim_time_reads_the_clock(tmp_path, capsys):
    bag = _sim_bag(tmp_path / 'bag')
    assert parity.main(['--adapter', 'parity_fakes:Doubling', '--bag', str(bag),
                        '--sim-time']) == 0
    plain = _bag(tmp_path / 'plain', [1.0])
    assert parity.main(['--adapter', 'parity_fakes:Doubling', '--bag', str(plain),
                        '--sim-time']) == 2
    assert '/clock' in capsys.readouterr().err


@pytest.mark.parametrize('text, params', [
    ('min_range: 2.0\n', {'min_range': 2.0}),
    ('ros__parameters:\n  min_range: 2.0\n', {'min_range': 2.0}),
    ('range_count:\n  ros__parameters:\n    min_range: 2.0\n', {'min_range': 2.0}),
    # /** applies to every node; the node's own value wins.
    ('/**:\n  ros__parameters:\n    min_range: 1.0\n    max_range: 9.0\n'
     'range_count:\n  ros__parameters:\n    min_range: 2.0\n',
     {'min_range': 2.0, 'max_range': 9.0}),
    ('/**:\n  ros__parameters:\n    max_range: 9.0\n', {'max_range': 9.0}),
])
def test_parameter_files_unwrap_to_the_one_nodes_values(tmp_path, text, params):
    path = tmp_path / 'params.yaml'
    path.write_text(text)
    assert parity.load_params(path) == params


@pytest.mark.parametrize('text, why', [
    ('a:\n  ros__parameters:\n    x: 1\nb:\n  ros__parameters:\n    x: 2\n', 'for a, b'),
    ('a:\n  ros__parameters:\n    x: 1\nmin_range: 2.0\n', 'mixes plain parameters'),
])
def test_parameter_files_that_name_no_single_node_are_refused(tmp_path, text, why):
    # Running on defaults instead could pass on the wrong configuration.
    path = tmp_path / 'params.yaml'
    path.write_text(text)
    with pytest.raises(ValueError, match=why):
        parity.load_params(path)


STACK = ('/**:\n  ros__parameters:\n    max_range: 9.0\n'
         '/perception/range_count:\n  ros__parameters:\n    min_range: 2.0\n'
         'other_node:\n  ros__parameters:\n    min_range: 7.0\n')


def test_a_named_node_takes_its_block_from_a_whole_stacks_file(tmp_path):
    path = tmp_path / 'stack.yaml'
    path.write_text(STACK)
    assert parity.load_params(path, 'range_count') == {'min_range': 2.0, 'max_range': 9.0}


@pytest.mark.parametrize('text, why', [
    ('other_node:\n  ros__parameters:\n    min_range: 7.0\n', 'no parameters for range_count'),
    ('/a/range_count:\n  ros__parameters: {}\n/b/range_count:\n  ros__parameters: {}\n',
     '2 blocks for range_count'),
])
def test_a_named_node_refuses_a_file_without_exactly_one_block_for_it(tmp_path, text, why):
    path = tmp_path / 'params.yaml'
    path.write_text(text)
    with pytest.raises(ValueError, match=why):
        parity.load_params(path, 'range_count')


def test_a_named_node_still_takes_plain_and_wildcard_files(tmp_path):
    path = tmp_path / 'params.yaml'
    path.write_text('/**:\n  ros__parameters:\n    max_range: 9.0\n')
    assert parity.load_params(path, 'range_count') == {'max_range': 9.0}
    path.write_text('min_range: 2.0\n')
    assert parity.load_params(path, 'range_count') == {'min_range': 2.0}


def test_command_line_uses_the_adapters_node_name(tmp_path, capsys):
    bag = _bag(tmp_path / 'bag', [1.0, 2.0])
    params = tmp_path / 'stack.yaml'
    params.write_text('doubling:\n  ros__parameters:\n    offset: 0.5\n'
                      'other_node:\n  ros__parameters:\n    offset: 0.0\n')
    code = parity.main(['--adapter', 'parity_fakes:NamedDoubling', '--bag', str(bag),
                        '--params', str(params)])
    # doubling's own offset reached the C++ side, so the run differs.
    assert code == 1 and capsys.readouterr().out.startswith('FAIL')


def test_a_crash_in_a_core_exits_2_not_1(tmp_path, capsys):
    bag = _bag(tmp_path / 'bag', [1.0])
    assert parity.main(['--adapter', 'parity_fakes:Crashing', '--bag', str(bag)]) == 2
    err = capsys.readouterr().err
    assert 'TypeError' in err and 'not a mismatch' in err


def test_command_line_reports_a_bag_it_cannot_open_with_exit_code_2(tmp_path, capsys):
    missing = tmp_path / 'no_such_bag.mcap'
    assert parity.main(['--adapter', 'parity_fakes:Doubling', '--bag', str(missing)]) == 2
    assert 'parity:' in capsys.readouterr().err


def test_command_line_reports_bad_input_with_exit_code_2(tmp_path, capsys):
    bag = _bag(tmp_path / 'bag', [1.0])
    assert parity.main(['--adapter', 'parity_fakes:Doubling', '--bag', str(bag),
                        '--topic', 'nope=/value']) == 2
    assert parity.main(['--adapter', 'parity_fakes', '--bag', str(bag)]) == 2
    assert 'parity:' in capsys.readouterr().err

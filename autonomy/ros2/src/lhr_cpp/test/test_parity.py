"""The parity harness compares a replay with a recorded one field by field and fails loudly."""

import json
import math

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


def _run(adapter, bag_paths, *args, **options):
    """Compare an adapter's core with a recording of the honest one."""
    honest = type(adapter)({})
    fed = {key: value for key, value in options.items() if key in ('limit', 'sim_time')}
    return parity.run(adapter, bag_paths, parity.record(honest, bag_paths, **fed),
                      *args, **options)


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


def test_relative_tolerance_scales_with_the_reference_value():
    tolerances = parity.Tolerances(parity.Tolerance(relative=1e-6))
    assert parity.compare(1e6, 1e6 + 0.5, tolerances) == []
    assert parity.compare(1.0, 1.0 + 0.5, tolerances) != []


@pytest.mark.parametrize('reference, output, detail', [
    ([1, 2, 3], [1, 2], 'length 3 in the reference, 2 in this run'),
    ({'a': 1}, {'b': 1}, 'keys differ'),
    (3, 4, 'integers differ'),
    ('left', 'right', 'values differ'),
    (True, 1, 'values differ'),
    (None, 0.0, 'values differ'),
])
def test_structural_differences_are_reported(reference, output, detail):
    problems = parity.compare(reference, output)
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
    # An adapter can give NumPy's bool and str where the reference has Python's.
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


def test_a_core_that_matches_the_recording_passes(tmp_path):
    bag = _bag(tmp_path / 'bag', [0.1 * i for i in range(20)])
    report = _run(parity_fakes.Doubling({}), [bag])
    assert report.passed
    assert (report.messages, report.outputs, report.mismatched) == (20, 20, 0)
    assert report.max_error == {'value': 0.0}


def test_a_drifting_core_fails_and_points_at_the_field(tmp_path):
    bag = _bag(tmp_path / 'bag', [1.0, 2.0, 3.0])
    report = _run(parity_fakes.Doubling({'offset': 1e-4}), [bag])
    assert not report.passed and report.mismatched == 3
    assert report.problems[0]['path'] == 'value'
    assert report.max_error['value'] == pytest.approx(1e-4)


def test_tolerance_absorbs_a_small_drift(tmp_path):
    bag = _bag(tmp_path / 'bag', [1.0, 2.0, 3.0])
    tolerances = parity.Tolerances.from_dict({'fields': {'value': {'abs': 1e-3}}})
    assert _run(parity_fakes.Doubling({'offset': 1e-4}), [bag], tolerances).passed


def test_a_message_the_decoder_refuses_is_skipped_not_fatal(tmp_path):
    bag = _bag(tmp_path / 'bag', [1.0, -1.0, 2.0, -3.0, 4.0])
    report = _run(parity_fakes.Picky({}), [bag])
    assert report.passed
    assert (report.messages, report.outputs, report.skipped) == (5, 3, 2)
    assert report.skips[0]['reason'] == 'negative value -1.0'
    assert report.skips[0]['stamp_ns'] == 1_050 * MS
    assert '2 messages skipped' in report.summary()


def test_an_output_only_one_run_produces_is_a_mismatch(tmp_path):
    bag = _bag(tmp_path / 'bag', [1.0] * 6)
    report = _run(parity_fakes.Doubling({'skip_every': 3}), [bag])
    assert report.mismatched == 2
    assert report.problems[0]['detail'] == 'only the reference produced an output'


def test_timer_ticks_land_at_the_same_simulated_times(tmp_path):
    # Messages every 50 ms from t = 1 s; the first tick is 100 ms after the
    # first message, then every 100 ms up to the last message at 1.45 s.
    bag = _bag(tmp_path / 'bag', [1.0] * 10)
    adapter = parity_fakes.Ticking({})
    report = _run(adapter, [bag])
    expected = [1_100 * MS, 1_200 * MS, 1_300 * MS, 1_400 * MS]
    assert [core.ticks for core in adapter.made] == [expected]
    assert report.passed and report.ticks == 4 and report.outputs == 4


def test_a_tick_sees_only_messages_recorded_before_it(tmp_path):
    bag = _bag(tmp_path / 'bag', [1.0] * 10)
    adapter = parity_fakes.Ticking({})
    _run(adapter, [bag])
    # The tick at 1.1 s follows the messages at 1.0 and 1.05 s and precedes
    # the one recorded at 1.1 s itself, as a timer due then would.
    assert adapter.made[0].totals_at_ticks == [2.0, 4.0, 6.0, 8.0]
    report = _run(parity_fakes.Ticking({'scale': 2.0}), [bag])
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
    report = _run(adapter, [_sim_bag(tmp_path / 'bag')], sim_time=True)
    assert report.passed and report.messages == 8
    expected = [k * 20 * MS for k in range(30) if k % 4 == 1]
    assert [core.stamps for core in adapter.made] == [expected]


def test_sim_time_ticks_as_the_clock_passes_each_deadline(tmp_path):
    adapter = parity_fakes.Ticking({})
    report = _run(adapter, [_sim_bag(tmp_path / 'bag')], sim_time=True)
    # First clock at 0, so ticks at 100, 200, ..., 500 ms of sim time; the
    # last clock is 580 ms.
    expected = [100 * MS, 200 * MS, 300 * MS, 400 * MS, 500 * MS]
    assert [core.ticks for core in adapter.made] == [expected]
    # Values arrive at sim 20, 100, 180, 260, ... ms; the tick at 100 ms runs
    # when the clock reaches 100 ms, before the value stamped 100 ms.
    assert adapter.made[0].totals_at_ticks == [1.0, 3.0, 4.0, 5.0, 6.0]
    assert report.passed and report.ticks == 5


def test_sim_time_needs_a_clock_in_the_bag(tmp_path):
    bag = _bag(tmp_path / 'bag', [1.0])
    with pytest.raises(ValueError, match='/clock'):
        _run(parity_fakes.Doubling({}), [bag], sim_time=True)


def test_each_bag_starts_a_fresh_core(tmp_path):
    first = _bag(tmp_path / 'a', [1.0, 2.0])
    second = _bag(tmp_path / 'b', [3.0])
    adapter = parity_fakes.Doubling({})
    report = _run(adapter, [first, second])
    assert report.passed and report.messages == 3
    assert [core.fed for core in adapter.made] == [2, 1]


def test_a_missing_topic_is_an_error_not_a_pass(tmp_path):
    bag = _bag(tmp_path / 'bag', [1.0], topic='/elsewhere')
    with pytest.raises(ValueError, match='/value'):
        _run(parity_fakes.Doubling({}), [bag])


def test_a_bag_may_lack_only_an_optional_input(tmp_path):
    class Optional(parity_fakes.Doubling):
        inputs = {'value': '/value', 'extra': '/extra'}
        optional_inputs = ('extra',)

    both = tmp_path / 'both'
    bags.write_messages(both, [('/value', Float64(data=1.0), 1_000 * MS),
                               ('/extra', Float64(data=2.0), 1_050 * MS)])
    assert _run(Optional({}), [both]).messages == 2
    report = _run(Optional({}), [_bag(tmp_path / 'value', [1.0, 2.0, 3.0])])
    assert report.passed and report.messages == 3
    with pytest.raises(ValueError, match='/value'):
        _run(Optional({}), [_bag(tmp_path / 'extra', [1.0], topic='/extra')])


def test_a_bag_with_no_requested_topic_raises(tmp_path):
    class AllOptional(parity_fakes.Doubling):
        optional_inputs = ('value',)

    with pytest.raises(ValueError, match='none of the requested topics'):
        _run(AllOptional({}), [_bag(tmp_path / 'other', [1.0], topic='/other')])


def test_nothing_compared_does_not_pass(tmp_path):
    bag = _bag(tmp_path / 'bag', [1.0, 2.0])
    report = _run(parity_fakes.Ticking({}), [bag], limit=1)
    assert report.outputs == 0 and not report.passed


def test_limit_caps_the_messages_read(tmp_path):
    bag = _bag(tmp_path / 'bag', [1.0] * 10)
    assert _run(parity_fakes.Doubling({}), [bag], limit=4).messages == 4


def test_a_reference_from_other_input_is_an_error_not_a_mismatch(tmp_path):
    bag = _bag(tmp_path / 'bag', [1.0, 2.0, 3.0])
    adapter = parity_fakes.Doubling({})
    with pytest.raises(ValueError, match='record it from the same bags'):
        parity.run(adapter, [bag], parity.record(adapter, [bag], limit=2))


# Recordings and goldens


def test_a_recording_keeps_every_bit_through_its_file(tmp_path):
    class Awkward(parity_fakes.Doubling):
        def core(self):
            return self

        def feed(self, name, data, stamp_ns):
            return {'x': 0.1 * data, 'nan': float('nan'), 'inf': float('-inf'), 'none': None,
                    'array': np.array([[data / 3.0]]), 'empty': np.zeros((0, 3)),
                    'flag': np.bool_(True), 'pair': (stamp_ns, 'left'),
                    'labels': [{7: 'blue', 10: None}]}

    bag = _bag(tmp_path / 'bag', [1.0, 2.0, 3.0])
    path = tmp_path / 'recording.json'
    parity.record(Awkward({}), [bag]).save(path)
    report = parity.run(Awkward({}), [bag], parity.Recording.load(path))
    assert report.passed, report.summary()
    assert report.outputs == 3


def test_an_output_the_core_reuses_is_recorded_as_it_was(tmp_path):
    class Reusing(parity_fakes.Doubling):
        def core(self):
            self.seen = []
            return self

        def feed(self, name, data, stamp_ns):
            self.seen.append(data)
            return self.seen

    recording = parity.record(Reusing({}), [_bag(tmp_path / 'bag', [1.0, 2.0])])
    assert recording.outputs() == [[1.0], [1.0, 2.0]]


OUTPUTS = [{'cones': [{'x': 1.0 + i, 'side': 'left'}] * (i + 1), 'ok': True} for i in range(5)]


def test_a_fingerprint_names_each_field_once():
    found = parity.fingerprint(OUTPUTS)
    assert sorted(found) == [
        'cones.length', 'cones[*].keys', 'cones[*].side', 'cones[*].x', 'keys', 'ok']
    assert found['cones[*].x']['count'] == 15 and found['cones.length']['count'] == 5
    assert found['cones[*].x'].keys() == {'count', 'sums'}
    assert parity.fingerprint([1.5, None])['(output)'].keys() == {'count', 'sums', 'exact'}


def _changed(change, outputs=OUTPUTS):
    outputs = json.loads(json.dumps(outputs))
    change(outputs)
    return outputs


def _golden(path, monkeypatch, outputs):
    """Write a golden file with the entry ``run``."""
    monkeypatch.setenv(parity.RECORD_GOLDEN, 'this test at 01234567')
    assert parity.check_golden(path, 'run', outputs) == []
    monkeypatch.delenv(parity.RECORD_GOLDEN)
    assert parity.check_golden(path, 'run', outputs) == []
    return path


def _changed_fields(problems):
    return {problem[0].rpartition('.')[0] or problem[0] for problem in problems}


@pytest.mark.parametrize('change, field', [
    (lambda outputs: outputs[3]['cones'][1].update(x=4.0 + 1e-6), 'cones[*].x'),
    (lambda outputs: outputs[3]['cones'][1].update(side='right'), 'cones[*].side'),
    (lambda outputs: outputs[3].update(ok=False), 'ok'),
    (lambda outputs: outputs.reverse(), 'cones[*].x'),
    (lambda outputs: outputs[3]['cones'][1].update(x=float('nan')), 'cones[*].x'),
    (lambda outputs: outputs[3]['cones'].pop(), 'cones.length'),
])
def test_a_golden_shows_one_changed_value(tmp_path, monkeypatch, change, field):
    path = _golden(tmp_path / 'golden.json', monkeypatch, OUTPUTS)
    assert field in _changed_fields(parity.check_golden(path, 'run', _changed(change)))


def test_a_golden_shows_where_a_nan_and_a_missing_field_are(tmp_path, monkeypatch):
    """Two outputs with the same values in other places are not the same run."""
    outputs = [{'x': float('nan')}, {'x': 1.0}, {'x': 2.0, 'layout': 3.0}, {'x': 4.0}]
    path = _golden(tmp_path / 'golden.json', monkeypatch, outputs)
    swapped = [outputs[1], outputs[0], *outputs[2:]]
    assert 'x' in _changed_fields(parity.check_golden(path, 'run', swapped))
    later = [*outputs[:2], {'x': 2.0}, {'x': 4.0, 'layout': 3.0}]
    assert {problem[0] for problem in parity.check_golden(path, 'run', later)} == {'keys.exact'}


# A drive around a circle: 200 ticks that each publish 60 points of the path.
RADIUS_M = 9.125
PATHS = [{'path': [[RADIUS_M * math.cos(0.03 * tick + 0.02 * point),
                    RADIUS_M * math.sin(0.03 * tick + 0.02 * point)]
                   for point in range(60)]} for tick in range(200)]


def _wider(by_m):
    def change(outputs):
        for output in outputs:
            output['path'] = [[value * (1.0 + by_m / RADIUS_M) for value in point]
                              for point in output['path']]
    return change


def _zigzag(outputs):
    for output in outputs:
        for index, point in enumerate(output['path']):
            point[0] += 0.001 if index % 2 else -0.001


def _one_point(outputs):
    outputs[120]['path'][30][1] += 1e-4


def _swap_ticks(outputs):
    outputs[50], outputs[51] = outputs[51], outputs[50]


@pytest.mark.parametrize('change', [
    _wider(0.5), _wider(0.001), _zigzag, _one_point, _swap_ticks],
    ids=['0.5 m too wide', '1 mm too wide', 'zigzag', 'one point 0.1 mm off', 'two ticks swapped'])
def test_a_golden_shows_an_error_that_a_mean_of_the_run_hides(tmp_path, monkeypatch, change):
    """The values that are right must not hide a local error, nor one that cancels."""
    tolerances = parity.Tolerances(parity.Tolerance(absolute=1e-6))
    path = _golden(tmp_path / 'golden.json', monkeypatch, PATHS)
    problems = parity.check_golden(path, 'run', _changed(change, PATHS), tolerances)
    assert [problem[0] for problem in problems] == ['path[*][*].sums']
    if change is _one_point:
        assert problems[0][1].startswith('1 of 750 blocks moved.')
        assert 'of outputs 120 to 120' in problems[0][1]


def test_a_golden_takes_the_package_tolerances_and_the_last_bit(tmp_path, monkeypatch):
    path = _golden(tmp_path / 'golden.json', monkeypatch, [{'x': 1.0, 'y': 1.0}])
    loose = parity.Tolerances.from_dict({'fields': {'x': {'abs': 1e-3}}})
    assert parity.check_golden(path, 'run', [{'x': 1.0005, 'y': 1.0}], loose) == []
    assert parity.check_golden(path, 'run', [{'x': 1.0, 'y': 1.0005}], loose)
    assert parity.check_golden(path, 'run', [{'x': 1.0, 'y': np.nextafter(1.0, 2.0)}]) == []


def test_a_golden_passes_when_each_value_is_within_its_tolerance(tmp_path, monkeypatch):
    """The room of a block's sum is the room of its values, so no run fails by addition."""
    path = _golden(tmp_path / 'golden.json', monkeypatch, PATHS)
    rng = np.random.default_rng(382)
    moved = [{'path': np.array(output['path']) + rng.choice([-1e-6, 1e-6], (60, 2))}
             for output in PATHS]
    tolerances = parity.Tolerances(parity.Tolerance(absolute=1.000001e-6))
    assert parity.check_golden(path, 'run', moved, tolerances) == []
    assert parity.check_golden(path, 'run', moved)


def test_a_golden_says_which_code_wrote_each_entry(tmp_path, monkeypatch):
    path = _golden(tmp_path / 'golden.json', monkeypatch, OUTPUTS)
    monkeypatch.setenv(parity.RECORD_GOLDEN, 'another core at 89abcdef')
    parity.check_golden(path, 'other', OUTPUTS)
    golden = json.loads(path.read_text())
    assert {name: entry['recorded'] for name, entry in golden.items()} == {
        'run': 'this test at 01234567', 'other': 'another core at 89abcdef'}
    monkeypatch.setenv(parity.RECORD_GOLDEN, '1')
    with pytest.raises(ValueError, match='names no commit'):
        parity.check_golden(path, 'run', OUTPUTS)


def test_a_golden_without_the_entry_is_an_error(tmp_path):
    path = tmp_path / 'golden.json'
    path.write_text('{}')
    with pytest.raises(ValueError, match='no entry run'):
        parity.check_golden(path, 'run', OUTPUTS)


# The command line


@pytest.fixture
def recorded(tmp_path, capsys):
    """Return a function that records a bag's outputs through the command line."""
    def record(bag, *options):
        path = tmp_path / f'{bag.name}.json'
        capsys.readouterr()
        assert parity.main(['--adapter', 'parity_fakes:Doubling', '--bag', str(bag),
                            '--record', str(path), *options]) == 0
        assert capsys.readouterr().out.startswith('recorded')
        return str(path)
    return record


def test_command_line_passes_and_writes_a_report(tmp_path, capsys, recorded):
    bag = _bag(tmp_path / 'bag', [1.0, 2.0])
    report_path = tmp_path / 'report.json'
    code = parity.main(['--adapter', 'parity_fakes:Doubling', '--bag', str(bag),
                        '--reference', recorded(bag), '--report', str(report_path)])
    assert code == 0 and capsys.readouterr().out.startswith('PASS')
    assert json.loads(report_path.read_text())['passed'] is True


def test_command_line_takes_ros_parameter_files_and_topic_overrides(
        tmp_path, capsys, recorded):
    bag = _bag(tmp_path / 'bag', [1.0, 2.0], topic='/recorded/value')
    params = tmp_path / 'params.yaml'
    params.write_text('range_count:\n  ros__parameters:\n    offset: 0.5\n')
    code = parity.main(['--adapter', 'parity_fakes:Doubling', '--bag', str(bag),
                        '--reference', recorded(bag, '--topic', 'value=/recorded/value'),
                        '--params', str(params), '--topic', 'value=/recorded/value'])
    assert code == 1 and capsys.readouterr().out.startswith('FAIL')


def test_command_line_sim_time_reads_the_clock(tmp_path, capsys, recorded):
    bag = _sim_bag(tmp_path / 'bag')
    assert parity.main(['--adapter', 'parity_fakes:Doubling', '--bag', str(bag),
                        '--reference', recorded(bag, '--sim-time'), '--sim-time']) == 0
    plain = _bag(tmp_path / 'plain', [1.0])
    assert parity.main(['--adapter', 'parity_fakes:Doubling', '--bag', str(plain),
                        '--reference', recorded(plain), '--sim-time']) == 2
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


def test_command_line_uses_the_adapters_node_name(tmp_path, capsys, recorded):
    bag = _bag(tmp_path / 'bag', [1.0, 2.0])
    params = tmp_path / 'stack.yaml'
    params.write_text('doubling:\n  ros__parameters:\n    offset: 0.5\n'
                      'other_node:\n  ros__parameters:\n    offset: 0.0\n')
    code = parity.main(['--adapter', 'parity_fakes:NamedDoubling', '--bag', str(bag),
                        '--reference', recorded(bag), '--params', str(params)])
    # doubling's own offset reached the core, so the run differs.
    assert code == 1 and capsys.readouterr().out.startswith('FAIL')


def test_a_crash_in_a_core_exits_2_not_1(tmp_path, capsys, recorded):
    bag = _bag(tmp_path / 'bag', [1.0])
    assert parity.main(['--adapter', 'parity_fakes:Crashing', '--bag', str(bag),
                        '--reference', recorded(bag)]) == 2
    err = capsys.readouterr().err
    assert 'TypeError' in err and 'not a mismatch' in err


def test_command_line_reports_a_bag_it_cannot_open_with_exit_code_2(tmp_path, capsys):
    missing = tmp_path / 'no_such_bag.mcap'
    assert parity.main(['--adapter', 'parity_fakes:Doubling', '--bag', str(missing),
                        '--record', str(tmp_path / 'out.json')]) == 2
    assert 'parity:' in capsys.readouterr().err


def test_command_line_reports_bad_input_with_exit_code_2(tmp_path, capsys):
    bag = _bag(tmp_path / 'bag', [1.0])
    out = ['--record', str(tmp_path / 'out.json')]
    assert parity.main(['--adapter', 'parity_fakes:Doubling', '--bag', str(bag),
                        '--topic', 'nope=/value', *out]) == 2
    assert parity.main(['--adapter', 'parity_fakes', '--bag', str(bag), *out]) == 2
    assert 'parity:' in capsys.readouterr().err
    # A reference is a file from --record, not a --report.
    report = tmp_path / 'report.json'
    report.write_text('{"passed": true}')
    assert parity.main(['--adapter', 'parity_fakes:Doubling', '--bag', str(bag),
                        '--reference', str(report)]) == 2
    assert 'not a recording' in capsys.readouterr().err


def test_command_line_does_not_record_a_run_without_outputs(tmp_path, capsys):
    bag = _bag(tmp_path / 'bag', [1.0])
    out = tmp_path / 'out.json'
    assert parity.main(['--adapter', 'parity_fakes:Ticking', '--bag', str(bag),
                        '--record', str(out)]) == 2
    assert 'nothing to record' in capsys.readouterr().err and not out.exists()

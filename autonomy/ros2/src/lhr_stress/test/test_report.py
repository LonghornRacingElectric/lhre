"""The reduction, the groups and the comparison of two versions, with results made by hand."""

from lhr_stress import report


def _result(seed, outcome, **values):
    return {'seed': seed, 'outcome': outcome, 'why': '', 'faults': {}, 'lap_s': 60.0, 'hits': 0,
            'worst_m': 0.5, 'last_pose': ['0x0p+0'], **values}


def test_the_reduction_keeps_only_the_cause_and_makes_it_small():
    calls = []

    def run(case):
        calls.append(case)
        bias = abs(case['faults'].get('gyro_bias', {}).get('size', 0.0))
        return {'outcome': 'left_course' if bias >= 0.004 else 'ok', 'why': '',
                'faults': case['faults']}

    case = {'seed': 1, 'faults': {'ghosts': {'size': 1.0}, 'gyro_bias': {'size': -0.016},
                                  'missing': {'cones': [[0.1, 0]]}}}
    reduced, result = report.reduce_case(case, run)
    assert set(reduced['faults']) == {'gyro_bias'}
    assert 0.004 <= abs(reduced['faults']['gyro_bias']['size']) < 0.0045
    assert result['faults'] == reduced['faults']
    assert len(case['faults']) == 3
    assert len(calls) < 40


def test_the_reduction_does_not_change_to_another_failure():
    def run(case):
        size = case['faults'].get('gyro_bias', {}).get('size', 0.0)
        outcome = 'left_course' if size > 0.01 else 'stopped' if size > 0.001 else 'ok'
        return {'outcome': outcome, 'why': '', 'faults': case['faults']}

    reduced, result = report.reduce_case(
        {'seed': 1, 'faults': {'gyro_bias': {'size': 0.016}}}, run)
    assert result['outcome'] == 'left_course'
    assert reduced['faults']['gyro_bias']['size'] > 0.01


def test_groups_start_with_the_worst_outcome():
    missing = {'missing': {'cones': [[0.1, 0], [0.2, 0]]}}
    found = report.groups([
        _result(1, 'cone_hit'), _result(2, 'cone_hit'),
        _result(3, 'left_course', faults=missing)])
    assert list(found) == [('left_course', '', ('missing',)), ('cone_hit', '', ())]
    assert '| left_course |  | missing | 1 | 2 | missing 2 | 3 |' in report.group_table(
        [_result(3, 'left_course', faults=missing)])


def test_pick_limits_each_kind_of_failure():
    results = [_result(k, 'stopped') for k in range(5)] + [_result(9, 'ok')]
    assert [result['seed'] for result in report.pick(results, 2)] == [0, 1]


def test_the_comparison_finds_better_and_worse_seeds():
    bias = {'gyro_bias': {'size': 0.01}}
    base = [_result(1, 'left_course', faults=bias), _result(2, 'ok'),
            _result(3, 'ok', faults=bias), _result(4, 'ok'), _result(5, 'stopped')]
    new = [_result(1, 'ok'), _result(2, 'stopped'), _result(3, 'ok'),
           _result(4, 'ok', last_pose=['0x1p+0']), _result(6, 'crash')]
    text = report.compare(base, new)
    assert text.startswith('4 seeds: 1 better, 1 worse, 1 with the same outcome')
    assert '| none | 2 | 100.0 % | 50.0 % | 0 | 1 |' in text
    assert '| gyro_bias | 2 | 50.0 % | 100.0 % | 1 | 0 |' in text
    assert '| left_course -> ok | 1 | 1 |' in text.split('| Worse')[0]
    assert '| ok -> stopped | 1 | 2 |' in text.split('| Worse')[1]
    assert 'crash' not in text


def test_equal_files_have_no_better_and_no_worse_table():
    text = report.compare([_result(1, 'ok')], [_result(1, 'ok')])
    assert text.startswith('1 seeds: 0 better, 0 worse, 0 with the same outcome')
    assert '| Better' not in text and '| Worse' not in text


def test_a_file_that_stopped_early_still_gives_its_results(tmp_path):
    path = tmp_path / 'a.jsonl'
    path.write_text('{"seed": 5}\n{"seed": 2}\n{"see')
    assert [result['seed'] for result in report.read(path)] == [2, 5]

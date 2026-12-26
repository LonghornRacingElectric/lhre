"""Check the bench replay comparison without a ROS installation."""

import json
from pathlib import Path
import subprocess
import sys

import pytest

SCRIPT = (Path(__file__).resolve().parents[4]
          / 'testing/2026-12-06-bench-session/compare_replay.py')


def run_comparison(tmp_path, expected, replay, tolerances):
    """Write input files and execute the comparison command."""
    paths = []
    for name, contents in zip(('expected', 'replay', 'tolerances'),
                              (expected, replay, tolerances)):
        path = tmp_path / f'{name}.json'
        path.write_text(json.dumps(contents))
        paths.append(str(path))
    return subprocess.run([sys.executable, str(SCRIPT), *paths],
                          text=True, capture_output=True)


@pytest.mark.parametrize('rate, status', [(0.99, 0), (0.98, 0), (0.97, 1)])
def test_replay_reports_metrics_and_enforces_the_tolerance(tmp_path, rate, status):
    expected = {'cones': {'blue.1': {'rate': 1.0}}, 'far_map_cones': 1}
    replay = {'cones': {'blue.1': {'rate': rate}}, 'far_map_cones': 2}
    tolerances = {'cones/blue.1/rate': 0.02, 'far_map_cones': 1}
    result = run_comparison(tmp_path, expected, replay, tolerances)
    assert result.returncode == status, result.stderr
    assert 'PASS far_map_cones' in result.stdout
    assert f'{"PASS" if status == 0 else "FAIL"} cones/blue.1/rate' in result.stdout


@pytest.mark.parametrize('value', [None, True, '0.9', float('nan'), float('inf')])
def test_replay_refuses_an_unscored_or_invalid_metric(tmp_path, value):
    result = run_comparison(tmp_path, {'colour_correct': 0.9}, {'colour_correct': value},
                            {'colour_correct': 0.05})
    assert result.returncode == 2
    assert 'Replay report metric colour_correct must be a finite number.' in result.stderr


def test_replay_refuses_missing_fusion_output(tmp_path):
    result = run_comparison(tmp_path, {'colour_correct': 0.9}, {},
                            {'colour_correct': 0.05})
    assert result.returncode == 2
    assert 'Replay report is missing metric colour_correct.' in result.stderr


@pytest.mark.parametrize('tolerances', [{}, {'processed': -0.1}, {'processed': float('nan')}])
def test_replay_requires_valid_tolerances(tmp_path, tolerances):
    result = run_comparison(tmp_path, {'processed': 0.99}, {'processed': 0.99}, tolerances)
    assert result.returncode == 2
    assert result.stderr

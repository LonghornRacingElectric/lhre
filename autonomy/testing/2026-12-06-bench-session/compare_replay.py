"""Compare two bench measurement reports against recorded tolerances."""

import argparse
import json
import math
from pathlib import Path


def number(value, label):
    """Read a finite JSON number."""
    if type(value) not in (float, int) or not math.isfinite(value):
        raise ValueError(f'{label} must be a finite number.')
    return value


def metric(report, path, label):
    """Read a numeric leaf by its slash-separated keys."""
    fields = path.split('/')
    if not all(fields):
        raise ValueError(f'Invalid metric path: {path!r}.')
    value = report
    for field in fields:
        if not isinstance(value, dict) or field not in value:
            raise ValueError(f'{label} is missing metric {path}.')
        value = value[field]
    return number(value, f'{label} metric {path}')


def compare(expected, replay, tolerances):
    """Return the result for every selected metric."""
    if not isinstance(tolerances, dict) or not tolerances:
        raise ValueError('Give at least one metric tolerance.')
    results = []
    for path, limit in sorted(tolerances.items()):
        limit = number(limit, f'Tolerance for {path}')
        if limit < 0:
            raise ValueError(f'Tolerance for {path} must be nonnegative.')
        reference = metric(expected, path, 'Expected report')
        actual = metric(replay, path, 'Replay report')
        delta = abs(actual - reference)
        passed = delta <= limit or math.isclose(delta, limit, rel_tol=1e-12)
        results.append((path, reference, actual, delta, limit, passed))
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('expected', type=Path, help='measurement JSON from the reference run')
    parser.add_argument('replay', type=Path, help='measurement JSON from the new replay')
    parser.add_argument('tolerances', type=Path, help='JSON object of metric paths and tolerances')
    args = parser.parse_args()
    try:
        results = compare(*(json.loads(path.read_text()) for path in
                            (args.expected, args.replay, args.tolerances)))
    except (OSError, ValueError, OverflowError) as error:
        parser.exit(2, f'{error}\n')

    for path, expected, actual, delta, limit, passed in results:
        verdict = 'PASS' if passed else 'FAIL'
        print(f'{verdict} {path}: expected={expected:g} replay={actual:g} '
              f'difference={delta:g} tolerance={limit:g}')
    return 0 if all(row[-1] for row in results) else 1


if __name__ == '__main__':
    raise SystemExit(main())

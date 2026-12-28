#!/usr/bin/env python3
"""
Turn results.csv into the markdown tables for the campaign README.

    python3 summarize.py results.csv [--expected expected.txt] > summary.md

With --expected it also gives the acceptance verdict and exits 1 on FAIL.
"""

import argparse
from collections import Counter
import csv
from pathlib import Path
from statistics import median
import sys

# Runs that say something about the stack; see analyze_run.py. A clean lap
# that did not complete (a cone hit, say) is a failure to fix, not a rerun.
FAULT_RESULTS = ('caught', 'wrong_check', 'missed', 'early_trip')
CLEAN_RESULTS = ('clean', 'false_trip', 'incomplete_lap')


def number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def fmt(values, how):
    # Markers such as 'never' are not numbers; leave them out of the statistic.
    nums = [n for n in (number(v) for v in values) if n is not None and n == n]
    return f'{how(nums):.2f}' if nums else '-'


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument('csv', type=Path)
    parser.add_argument('--expected', type=Path, help='one planned run ID per line')
    args = parser.parse_args()
    rows = []
    if args.csv.is_file():
        with args.csv.open(newline='') as stream:
            rows = list(csv.DictReader(stream))
    elif args.expected is None:
        parser.error(f'missing results: {args.csv}')
    faulted = [r for r in rows if r['result'] in FAULT_RESULTS]
    clean = [r for r in rows if r['result'] in CLEAN_RESULTS]
    unscored = [r for r in rows
                if r['result'] not in FAULT_RESULTS + CLEAN_RESULTS]

    print('| Fault | v_max (m/s) | Speed at fault, median (m/s) | Runs | '
          'Caught by expected check | Tripped before the fault | '
          'Trip latency, median (s) | Stop distance, max (m) | '
          'PDR formula, max (m) | Within formula | Within trip limit | Stack reacts | '
          'Stops on the course |')
    print('|---|---|---|---|---|---|---|---|---|---|---|---|---|')
    groups = {}
    for r in faulted:
        groups.setdefault((r['case'], r['v_max']), []).append(r)
    for (case, v), rs in sorted(groups.items()):
        caught = sum(r['result'] == 'caught' for r in rs)
        early = sum(r['result'] == 'early_trip' for r in rs)
        within = sum(r['within_pdr'] == 'True' for r in rs)
        timely = sum(r.get('within_trip_limit') == 'True' for r in rs)
        timing = f'{timely}/{len(rs)}' if any(r.get('within_trip_limit') for r in rs) else '-'
        reacts = sum(r.get('mission_stops') in ('True', 'n/a') and r.get('commands_stop') == 'True'
                     for r in rs)
        stays = sum(r.get('off_course') == 'False' and r.get('cones_hit') == '0' for r in rs)
        # A campaign from before #619 has no such columns.
        reaction = f'{reacts}/{len(rs)}' if any(r.get('commands_stop') for r in rs) else '-'
        course = f'{stays}/{len(rs)}' if any(r.get('off_course') for r in rs) else '-'
        print(f"| `{case}` | {v} | {fmt([r['v_at_fault'] for r in rs], median)} | "
              f'{len(rs)} | {caught}/{len(rs)} | {early} | '
              f"{fmt([r['trip_latency_s'] for r in rs], median)} | "
              f"{fmt([r['stop_dist_m'] for r in rs], max)} | "
              f"{fmt([r['pdr_dist_m'] for r in rs], max)} | "
              f'{within}/{len(rs)} | {timing} | {reaction} | {course} |')

    freezes = [r for r in faulted
               if r['case'] == 'steer_freeze' and r.get('latency_from_visible_s')]
    if freezes:
        # A frozen actuator only shows once the command moves off the
        # frozen angle; the STEER_TRACKING budget runs from there (#208).
        print()
        print(f'`steer_freeze`: visible {fmt([r["visible_after_s"] for r in freezes], median)} s '
              f'after the freeze (median), then tripped within '
              f'{fmt([r["latency_from_visible_s"] for r in freezes], max)} s.')

    others = [r for r in faulted if r['result'] in ('early_trip', 'wrong_check')]
    if others:
        # Name the check, so a trip nothing injected (PERCEPTION_STALE on a
        # frozen cone map, say) reads as what it is.
        print()
        print('Tripped by another check: ' + ', '.join(
            f"{r['id']} {r['tripped'] or '?'} "
            f"({'before' if r['result'] == 'early_trip' else 'after'} the fault)"
            for r in others))

    ignored = [r for r in faulted
               if 'False' in (r.get('mission_stops'), r.get('commands_stop'))]
    if ignored:
        # The simulator brakes on the trip alone, so these cars stopped all the same.
        print()
        print('The stack did not react to the trip: ' + ', '.join(
            r['id'] + ' (' + ' and '.join(
                what for key, what in (('mission_stops', 'no lasting EMERGENCY'),
                                       ('commands_stop', 'speed command not 0'))
                if r.get(key) == 'False') + ')'
            for r in ignored))

    strayed = [r for r in faulted
               if r.get('off_course') == 'True' or r.get('cones_hit') not in (None, '', '0')]
    if strayed:
        print()
        print('Left the course or hit a cone after the fault: ' + ', '.join(
            r['id'] + ' (' + ' and '.join(
                (['off the course'] if r['off_course'] == 'True' else [])
                + ([f"cones hit: {r['cones_hit']}"] if r['cones_hit'] != '0' else [])) + ')'
            for r in strayed))

    slow = [r for r in faulted if r.get('at_speed') == 'False']
    if slow:
        # A tier is only tested at its speed (#207); say which runs were not.
        print()
        print('Faulted under 90% of v_max, so they do not test their tier: '
              + ', '.join(f"{r['id']} ({r['v_at_fault']} m/s)" for r in slow))

    if clean:
        trips = [r for r in clean if r['result'] == 'false_trip']
        short = [r for r in clean if r['result'] == 'incomplete_lap']
        print()
        print(f'Clean laps: {len(clean)} runs, {len(trips)} false trips'
              + (' (' + ', '.join(f"{r['id']} {r['tripped']}" for r in trips) + ')'
                 if trips else '')
              + f', {len(short)} incomplete'
              + (' (' + ', '.join(r['id'] for r in short) + ')' if short else '') + '.')
    if unscored:
        print()
        print('Not scored (rerun these): '
              + ', '.join(f"{r['id']} ({r['result']})" for r in unscored))

    stopped = [r for r in rows if r.get('clock_ran') == 'False']
    if stopped:
        print()
        print('The simulated clock stopped for 1 s or more, so these runs fail: '
              + ', '.join(f"{r['id']} ({r['clock_pause_s']} s)" for r in stopped))

    # The criteria give no run its own settings, so a campaign that changed
    # any (EXTRA, or a safety timer) is a diagnostic, whatever its rows show.
    diagnostic = sorted({s for r in rows for s in (r.get('overrides') or '').split()})
    if diagnostic:
        print()
        print('Diagnostic, not acceptance: runs used settings outside the gate stack '
              'and launch defaults: ' + ' '.join(diagnostic))

    if args.expected is None:
        return 0
    expected = args.expected.read_text().split()
    counts = Counter(row['id'] for row in rows)
    passing = {row['id'] for row in rows if row.get('passed') == 'True'}
    failures = [run for run in expected if counts[run] != 1 or run not in passing]
    extra = sorted(counts.keys() - set(expected))
    complete = bool(expected) and len(expected) == len(set(expected))
    ok = complete and not failures and not extra and not diagnostic
    print(f'\nAcceptance: {"PASS" if ok else "FAIL"}, '
          f'{len(expected) - len(failures)} of {len(expected)} planned rows passed.')
    if failures:
        print('Missing, duplicate or failed rows: ' + ', '.join(failures))
    if extra:
        print('Unexpected rows: ' + ', '.join(extra))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())

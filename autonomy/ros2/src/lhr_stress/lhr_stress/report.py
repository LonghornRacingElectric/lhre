"""Reduce failing cases to their smallest faults, group them, and compare two versions."""

import copy
import json
from statistics import median

from lhr_stress.faults import ALL, describe, size_of, smaller, without

# Outcomes, the worst first. The first six are a car that is not under control.
OUTCOMES = ('crash', 'left_course', 'wrong_way', 'no_finish', 'early_finish', 'late_stop',
            'cone_hit', 'stopped', 'no_start', 'safe_stop', 'ok')


def read(path):
    """Return the results of one file in the order of their seeds."""
    with open(path, encoding='utf-8') as file:
        # The last line has no end if the run stopped while it wrote it.
        lines = [json.loads(line) for line in file if line.endswith('\n')]
    return sorted(lines, key=lambda result: result['seed'])


def reduce_case(case, run):
    """
    Return the smallest case that still fails in the same way, and its result.

    First each fault goes that is not necessary. Then each fault that is left
    becomes smaller, until a smaller one no longer gives the failure.
    """
    first = run(case)

    def fails(candidate):
        result = run(candidate)
        same = result['outcome'] == first['outcome'] and (
            first['outcome'] not in ('safe_stop', 'no_start') or result['why'] == first['why'])
        return result if same else None

    result = first
    changed = True
    while changed:
        changed = False
        for name in list(case['faults']):
            candidate = without(case, name)
            found = fails(candidate)
            if found:
                case, result, changed = candidate, found, True
    for name in list(case['faults']):
        for _ in range(8):
            for fault in smaller(name, case['faults'][name]):
                candidate = copy.deepcopy(case)
                candidate['faults'][name] = fault
                found = fails(candidate)
                if found:
                    case, result = candidate, found
                    break
            else:
                break
    return case, result


def pick(results, each):
    """Return at most ``each`` failures of every (outcome, reason), in the order of the file."""
    counts, picked = {}, []
    for result in results:
        key = result['outcome'], result['why']
        if result['outcome'] != 'ok' and counts.setdefault(key, 0) < each:
            counts[key] += 1
            picked.append(result)
    return picked


def groups(reduced):
    """Return {(outcome, reason, fault names): results}, the largest group first."""
    found = {}
    for result in reduced:
        found.setdefault(
            (result['outcome'], result['why'], tuple(result['faults'])), []).append(result)
    order = {name: k for k, name in enumerate(OUTCOMES)}
    return dict(sorted(found.items(), key=lambda item: (order[item[0][0]], -len(item[1]))))


def table(rows):
    """Return rows of text as a markdown table. The first row is the head."""
    lines = ['| ' + ' | '.join(map(str, row)) + ' |' for row in rows]
    lines.insert(1, '|' + '---|' * len(rows[0]))
    return '\n'.join(lines)


def count_table(results):
    """Return a table of the outcomes and their reasons."""
    counts = {}
    for result in results:
        key = result['outcome'], result['why'].split(':')[0]
        counts[key] = counts.get(key, 0) + 1
    order = sorted(counts, key=lambda key: (OUTCOMES.index(key[0]), -counts[key]))
    return table([('outcome', 'reason', 'runs', 'part')] + [
        (*key, counts[key], f'{100 * counts[key] / len(results):.1f} %') for key in order])


def group_table(reduced):
    """
    Return a table of the groups, with the smallest faults and one seed.

    A combination of faults that occurs once is only counted.
    """
    rows = [('outcome', 'reason', 'smallest faults', 'runs', 'median size', 'least', 'seed')]
    single = 0
    for (outcome, why, names), results in groups(reduced).items():
        if len(names) > 1 and len(results) == 1:
            single += 1
            continue
        least = min(results, key=lambda result: sum(
            abs(size_of(name, fault)) for name, fault in result['faults'].items()))
        middle = ', '.join(f'{median(abs(size_of(n, r["faults"][n])) for r in results):.3g}'
                           for n in names)
        rows.append((outcome, why, ' + '.join(names) or 'none', len(results), middle,
                     describe(least['faults']), least['seed']))
    return f'{table(rows)}\n\nCombinations of faults that occur once: {single}'


def compare(base, new):
    """Return a report about the runs that got better and worse, with their seeds."""
    old = {result['seed']: result for result in base}
    pairs = [(old[result['seed']], result) for result in new if result['seed'] in old]
    better, worse, moved = {}, {}, 0
    for before, after in pairs:
        ranks = [OUTCOMES.index(result['outcome']) for result in (before, after)]
        if ranks[0] != ranks[1]:
            changes = better if ranks[1] > ranks[0] else worse
            changes.setdefault((before['outcome'], after['outcome']), []).append(after['seed'])
        elif before.get('last_pose') != after.get('last_pose'):
            moved += 1
    out = [f'{len(pairs)} seeds: {sum(map(len, better.values()))} better, '
           f'{sum(map(len, worse.values()))} worse, {moved} with the same outcome and another '
           'line, the rest is the same to the last bit.', '']
    rows = [('outcome', 'base', 'new', 'change')]
    for outcome in OUTCOMES:
        counts = [sum(pair[k]['outcome'] == outcome for pair in pairs) for k in (0, 1)]
        if any(counts):
            rows.append((outcome, *counts, f'{counts[1] - counts[0]:+d}'))
    out += [table(rows), '']
    both = [pair for pair in pairs if all(r['outcome'] in ('ok', 'cone_hit') for r in pair)]
    if both:
        rows = [('laps that both finish', 'base', 'new')]
        for key, title in (('lap_s', 'mean lap time, s'), ('hits', 'cones hit'),
                           ('worst_m', 'mean largest cross-track error, m')):
            sums = [sum(pair[k][key] for pair in both) for k in (0, 1)]
            rows.append((title, *(
                value if key == 'hits' else f'{value / len(both):.3f}' for value in sums)))
        out += [table(rows), '']
    rows = [('fault', 'runs', 'ok in base', 'ok in new', 'better', 'worse')]
    changed = [set().union(*changes.values()) for changes in (better, worse)]
    for name in ('', *ALL):
        found = [pair for pair in pairs
                 if (name in pair[0]['faults'] if name else not pair[0]['faults'])]
        if found:
            rows.append((name or 'none', len(found), *(
                f'{100 * sum(pair[k]["outcome"] == "ok" for pair in found) / len(found):.1f} %'
                for k in (0, 1)), *(
                sum(pair[0]['seed'] in seeds for pair in found) for seeds in changed)))
    out += [table(rows), '']
    for title, changes in (('Better', better), ('Worse', worse)):
        rows = [(title, 'runs', 'seeds')]
        for (before, after), seeds in sorted(changes.items(), key=lambda item: -len(item[1])):
            shown = ' '.join(map(str, seeds[:12])) + (' ...' if len(seeds) > 12 else '')
            rows.append((f'{before} -> {after}', len(seeds), shown))
        if len(rows) > 1:
            out += [table(rows), '']
    return '\n'.join(out)

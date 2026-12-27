"""``python3 -m lhr_stress``: run random cases, reduce the failures, compare two versions."""

import argparse
from functools import partial
import json
from multiprocessing import Pool
import os
import sys
import time

from lhr_stress import report
from lhr_stress.faults import ALL, describe, draw_case


def _run(case, trace=False):
    from lhr_stress.loop import run_case
    try:
        return run_case(case, trace)
    except Exception as error:  # noqa: B902, BLE001 (a crash of a core is a result too)
        return {'seed': case['seed'], 'course': case['course']['family'],
                'camera': case['camera'], 'faults': case['faults'], 'outcome': 'crash',
                'why': f'{type(error).__name__}: {error}'}


def _reduce(only, result):
    case, reduced = report.reduce_case(draw_case(result['seed'], only), _run)
    # The case itself makes the picture later. The seed alone gives the case with all faults.
    return {**reduced, 'case': case}


def seeds_of(text):
    """Return the seeds of '7', '0-999', '3,5,8' or of a file with one seed on each line."""
    if os.path.exists(text):
        with open(text, encoding='utf-8') as file:
            text = ','.join(line.split('#')[0].strip() for line in file)
    seeds = []
    for part in filter(None, text.split(',')):
        first, _, last = part.partition('-')
        seeds += range(int(first), int(last or first) + 1)
    return seeds


def _parser():
    parser = argparse.ArgumentParser(prog='lhr_stress', description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)

    def command(name, text):
        sub = commands.add_parser(name, help=text)
        sub.add_argument('--workers', type=int, default=os.cpu_count())
        sub.add_argument('--only', nargs='*', choices=ALL,
                         help='draw only these faults, or no fault if there is no name')
        return sub

    run = command('run', 'run cases and write one line of JSON for each')
    run.add_argument('seeds', help="'7', '0-999', '3,5,8' or a file with one seed on each line")
    run.add_argument('--out', default=os.devnull, help='the file for the results')
    reduce = command('reduce', 'find the smallest faults for the failures of a result file')
    reduce.add_argument('results')
    reduce.add_argument('--each', type=int, default=20, help='cases of each kind of failure')
    reduce.add_argument('--out', default=os.devnull, help='the file for the reduced results')
    show = command('show', 'draw one case, or a line of a reduced file, as a PNG')
    show.add_argument('case', help='a seed, or FILE:SEED for a case of a reduced file')
    show.add_argument('out')
    compare = command('compare', 'compare two result files of the same seeds')
    compare.add_argument('base')
    compare.add_argument('new')
    return parser


def _show(args):
    name, _, seed = args.case.rpartition(':')
    if name:
        case = next(result['case'] for result in report.read(name)
                    if result['seed'] == int(seed))
    else:
        case = draw_case(int(seed), args.only)
    from lhr_stress.plot import draw
    result = _run(case, trace=True)
    if result['outcome'] != 'crash':
        draw(result, args.out)
    result.pop('trace', None)
    print(json.dumps(result), describe(case['faults']), sep='\n')


def main(argv=None):
    """Entry point."""
    args = _parser().parse_args(argv)
    start = time.monotonic()
    if args.command == 'compare':
        print(report.compare(report.read(args.base), report.read(args.new)))
        return
    if args.command == 'show':
        _show(args)
        return
    if args.command == 'run':
        work, jobs = _run, [draw_case(seed, args.only) for seed in seeds_of(args.seeds)]
    else:
        work = partial(_reduce, args.only)
        jobs = report.pick(report.read(args.results), args.each)
    results = []
    with Pool(args.workers) as pool, open(args.out, 'w', encoding='utf-8') as file:
        # Each result goes to the file at once, so a run that stops early loses nothing.
        for result in pool.imap_unordered(work, jobs):
            file.write(json.dumps(result) + '\n')
            file.flush()
            results.append(result)
    results.sort(key=lambda result: result['seed'])
    print(report.count_table(results) if args.command == 'run' else report.group_table(results))
    print(f'{len(results)} cases in {time.monotonic() - start:.0f} s', file=sys.stderr)


if __name__ == '__main__':
    main()

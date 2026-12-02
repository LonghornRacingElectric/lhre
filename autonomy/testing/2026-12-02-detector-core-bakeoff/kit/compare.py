"""Compare an implementation's output to the expected output.

    python3 compare.py EXPECTED.txt ACTUAL.txt
Exit 0 when every scan matches: same detection and cone-map counts, same
order, coordinates within 1e-6 m, identical observation counts.
"""
import sys

TOL = 1e-6


def parse(path):
    scans, cur = [], None
    for n, line in enumerate(open(path), 1):
        f = line.split()
        if not f:
            continue
        if f[0] == 'scan':
            cur = {'i': int(f[1]), 'nd': int(f[2]), 'nm': int(f[3]), 'd': [], 'm': []}
            scans.append(cur)
        elif f[0] == 'd':
            cur['d'].append((float(f[1]), float(f[2])))
        elif f[0] == 'm':
            cur['m'].append((float(f[1]), float(f[2]), int(f[3])))
        else:
            raise ValueError(f'{path}:{n}: unexpected line {line!r}')
    return scans


def main():
    exp, act = parse(sys.argv[1]), parse(sys.argv[2])
    if len(act) != len(exp):
        print(f'FAIL scan count: expected {len(exp)}, got {len(act)}')
        return 1
    bad = 0
    for e, a in zip(exp, act):
        problem = None
        if (len(a['d']), len(a['m'])) != (e['nd'], e['nm']) or (a['nd'], a['nm']) != (e['nd'], e['nm']):
            problem = f"counts: expected d={e['nd']} m={e['nm']}, got d={len(a['d'])} m={len(a['m'])}"
        else:
            for k, (pe, pa) in enumerate(zip(e['d'], a['d'])):
                if abs(pe[0] - pa[0]) > TOL or abs(pe[1] - pa[1]) > TOL:
                    problem = f'detection {k}: expected {pe}, got {pa}'
                    break
            if problem is None:
                for k, (pe, pa) in enumerate(zip(e['m'], a['m'])):
                    if abs(pe[0] - pa[0]) > TOL or abs(pe[1] - pa[1]) > TOL or pe[2] != pa[2]:
                        problem = f'map entry {k}: expected {pe}, got {pa}'
                        break
        if problem:
            bad += 1
            if bad <= 3:
                print(f"FAIL scan {e['i']}: {problem}")
    if bad:
        print(f'FAIL {bad}/{len(exp)} scans differ')
        return 1
    print(f'PASS {len(exp)} scans')
    return 0


if __name__ == '__main__':
    sys.exit(main())

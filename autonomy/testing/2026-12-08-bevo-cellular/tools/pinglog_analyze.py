#!/usr/bin/env python3
"""Summarize a `ping -D -O -i 0.05` log between two epoch times: RTT, loss and outage gaps."""
import re
import sys

path, t0, t1 = sys.argv[1], float(sys.argv[2]), float(sys.argv[3])
rx = re.compile(r'^\[(\d+\.\d+)\] 64 bytes .* icmp_seq=(\d+) .* time=([\d.]+) ms')
miss = re.compile(r'^\[(\d+\.\d+)\] no answer yet for icmp_seq=(\d+)')
replies, sent_seq = [], set()
for line in open(path):
    m = rx.match(line)
    if m:
        t, seq, rtt = float(m[1]), int(m[2]), float(m[3])
        if t0 <= t <= t1:
            replies.append((t, seq, rtt))
        continue
    m = miss.match(line)
    if m and t0 <= float(m[1]) <= t1:
        sent_seq.add(int(m[2]))
if not replies:
    sys.exit('no replies in window')
seqs = [s for _, s, _ in replies]
lo, hi = min(seqs), max(seqs)
expected = hi - lo + 1
got = len(set(seqs))
rtts = sorted(r for _, _, r in replies)
def p(q):
    return rtts[min(len(rtts) - 1, int(q / 100 * (len(rtts) - 1)))]
times = sorted(t for t, _, _ in replies)
gaps = sorted(((b - a) * 1000, a) for a, b in zip(times, times[1:], strict=False))
big = [g for g in gaps if g[0] > 250]
print(f'window {t1 - t0:.0f} s, expected {expected} replies at 20 Hz, got {got}, loss {100 * (expected - got) / expected:.2f}%')
print(f'RTT ms: p50 {p(50):.0f}  p90 {p(90):.0f}  p99 {p(99):.0f}  max {rtts[-1]:.0f}')
print('longest gaps between replies (ms): ' + ', '.join(f'{g:.0f}' for g, _ in gaps[-8:][::-1]))
print(f'gaps > 250 ms: {len(big)}; > 500 ms: {sum(g > 500 for g, _ in gaps)}; > 1000 ms: {sum(g > 1000 for g, _ in gaps)}')
for g, a in sorted(big, key=lambda x: x[1]):
    print(f'  {g:.0f} ms gap starting {a - t0:.1f} s into the window')

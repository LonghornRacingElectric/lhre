#!/usr/bin/env python3
"""Make the tables and figures of the BEVO cellular campaign from its data folder.

Usage:
    python3 report.py DATA_DIR            # write figures/, results.csv and the README tables
    python3 report.py DATA_DIR --print    # print the tables only and change no file

It reads every run it finds in DATA_DIR and DATA_DIR/results, so rerun it
after more runs. DATA_DIR can be the kit folder on hil. It reads:

    <YYYYMMDD-HHMMSS>/results.jsonl    run_bevo_tests.sh: the parked test set
    drive-video-<stamp>/console.log    run_drive_video.sh: UDP bursts
    flood-<stamp>/tcp_flood.txt        run_flood_lap.sh: TCP flood and tailscaled CPU
    flood-<stamp>/udp_*.txt            run_flood_lap.sh: UDP streams after the flood
    pinglog-<stamp>.txt                pinglog-start.sh: 20 Hz ping from hil to BEVO
    markers.txt                        "<epoch> <HH:MM:SS> <NAME> START|END" lines
    can-net-<stamp>/can_ids.txt        can_ids.py: per-ID survey, listen-only
    can-net-<stamp>/can_net.txt        bevo_can_net.sh: bitrate, state, bus errors, LAN
    can-stats-<HHMMSS>.txt             `ip -s link` RX counters
    bevo-extra-<HHMMSS>.txt            bevo_extra.sh: top processes on BEVO
    modem-<HHMMSS>.txt                 modem_snapshot.py: Quectel AT replies

The README tables sit between "<!-- begin report: NAME -->" and
"<!-- end report: NAME -->" lines, with a blank line on each side so that
Markdown renders them. This script replaces only those blocks.
Needs Python 3.10 or later and matplotlib. All times are local (CST).
"""
import argparse
import csv
import datetime as dt
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
TZ = dt.timezone(dt.timedelta(hours=-6), 'CST')  # Austin in December
PING_INTERVAL_S = 0.05  # pinglog-start.sh: ping -i 0.05
OUTAGE_MIN_S = 5.0      # a loss run this long means BEVO was off the tailnet
REJOIN_S = 60.0         # look this far after an outage for rejoin losses and late replies
REJOIN_PAD_S = 10.0     # a rejoin ends this long after its last loss or late reply
LATE_MS = 1000.0        # a reply this old during a rejoin was held in a queue
CPU_LEAD_S = 2.0        # run_flood_lap.sh starts cpu_sample.py 2 s before the flood
UDP_TAIL_S = 1.5        # netprobe.py udp_up waits this long after a stream
TIMEOUTS_S = (0.25, 0.5, 0.75, 1.0, 2.0)

# Light-mode categorical slots from the dataviz reference palette, validated
# as a set. Text stays in the text inks.
BLUE, ORANGE, AQUA, VIOLET = '#257de0', '#f47230', '#00b894', '#6a4ce2'
INK, INK2, GRID, OUTAGE = '#191919', '#666666', '#e6e6e6', '#d0d0d0'


def clock(t):
    return dt.datetime.fromtimestamp(t, TZ).strftime('%H:%M:%S')


def stamp_epoch(date8, hhmmss):
    d = dt.datetime.strptime(date8 + hhmmss.replace(':', ''), '%Y%m%d%H%M%S')
    return d.replace(tzinfo=TZ).timestamp()


def pct(values, p):
    """Nearest-rank percentile, as netprobe.py computes it."""
    if not values:
        return None
    s = sorted(values)
    return s[min(len(s) - 1, max(0, round(p / 100 * (len(s) - 1))))]


def fmt(v, nd=0, unit=''):
    if v is None:
        return 'n/a'
    s = f'{v:,.{nd}f}' if isinstance(v, float) else f'{v:,}'
    return s + unit


def table(head, rows):
    out = ['| ' + ' | '.join(head) + ' |', '|' + '|'.join(' --- ' for _ in head) + '|']
    out += ['| ' + ' | '.join(str(c) for c in r) + ' |' for r in rows]
    return '\n'.join(out)


# ---------------------------------------------------------------- inputs

@dataclass
class Window:
    label: str
    kind: str          # run, burst, flood_tcp, flood_udp, parked, outage, rejoin, other
    t0: float
    t1: float
    data: dict = field(default_factory=dict)


@dataclass
class Probe:
    sent: float
    recv: float | None
    rtt_ms: float | None


PING_RX = re.compile(r'^\[(\d+\.\d+)\] \d+ bytes from .*icmp_seq=(\d+) .*time=([\d.]+) ms')
PING_MISS = re.compile(r'^\[(\d+\.\d+)\] no answer yet for icmp_seq=(\d+)')


def read_pinglog(path):
    """One Probe per sequence number.

    `ping -O` prints "no answer yet" for every probe with no reply before the
    next send, 50 ms later. Most of those replies arrive later, so only a
    sequence number with no reply line at all is a loss.
    """
    replies, late = {}, {}
    for line in path.read_text(errors='replace').splitlines():
        m = PING_RX.match(line)
        if m:
            replies.setdefault(int(m[2]), (float(m[1]), float(m[3])))
            continue
        m = PING_MISS.match(line)
        if m:
            late.setdefault(int(m[2]), float(m[1]))
    probes = []
    for seq in sorted(set(replies) | set(late)):
        if seq in replies:
            recv, rtt = replies[seq]
            probes.append(Probe(recv - rtt / 1000, recv, rtt))
        else:
            probes.append(Probe(late[seq] - PING_INTERVAL_S, None, None))
    return probes


def read_markers(path):
    """Pair "<NAME> START" and "<NAME> END" lines into windows.

    An END with no START starts at the marker before it (UDP48 END follows
    FLOOD END in run_flood_lap.sh).
    """
    if not path.exists():
        return []
    marks = []
    for line in path.read_text().splitlines():
        parts = re.sub(r'\(.*?\)', '', line).split()
        if len(parts) >= 4 and parts[-1] in ('START', 'END'):
            marks.append((float(parts[0]), parts[2], parts[-1]))
    open_, out, prev = {}, [], None
    for t, name, what in marks:
        if what == 'START':
            open_[name] = t
        else:
            t0 = open_.pop(name, prev)
            if t0 is not None:
                out.append(marker_window(name, t0, t))
        prev = t
    return out


def marker_window(name, t0, t1):
    m = re.fullmatch(r'([A-Z]+?)(\d*)', name)
    base, num = (m[1], m[2]) if m else (name, '')
    if base == 'RUN':
        return Window(f'Run {num or 1}', 'run', t0, t1)
    if base == 'FLOOD':
        return Window(f'Flood lap TCP {num}'.strip(), 'flood_tcp', t0, t1)
    if base == 'UDP':
        return Window('Flood lap UDP 4 and 8 Mbit/s', 'flood_udp', t0, t1)
    return Window(name.title(), 'other', t0, t1)


def read_jsonl(path):
    out = []
    for line in path.read_text(errors='replace').splitlines():
        line = line.strip()
        if line.startswith('{'):
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return out


def find(data, pattern):
    """Matches in DATA and in DATA/results, so DATA can be the kit folder on hil."""
    return sorted({*data.glob(pattern), *(data / 'results').glob(pattern)}, key=lambda p: p.name)


def read_bursts(data):
    bursts = []
    for d in find(data, 'drive-video-*'):
        date8 = d.name.split('-')[2]
        cur = None
        for line in (d / 'console.log').read_text(errors='replace').splitlines():
            m = re.match(r'== burst (\d+) (\d\d:\d\d:\d\d)', line)
            if m:
                cur = stamp_epoch(date8, m[2])
            elif line.startswith('{') and cur is not None:
                r = json.loads(line)
                bursts.append(Window('', 'burst', cur, cur + r['seconds'], r))
                cur = None
    bursts.sort(key=lambda w: w.t0)
    for i, w in enumerate(bursts, 1):
        w.label = f'B{i}'
    return bursts


def read_floods(data, markers):
    floods = []
    for d in find(data, 'flood-*'):
        t_dir = stamp_epoch(*d.name.split('-')[1:3])
        tcp_win = next((w for w in markers if w.kind == 'flood_tcp' and 0 <= w.t0 - t_dir < 120), None)
        udp_win = next((w for w in markers if w.kind == 'flood_udp' and tcp_win and abs(w.t0 - tcp_win.t1) < 1), None)
        f = {'dir': d.name, 'tcp': None, 'cpu': [], 'udp': [], 'tcp_win': tcp_win, 'udp_win': udp_win}
        tcp = d / 'tcp_flood.txt'
        if tcp.exists():
            recs = read_jsonl(tcp)
            f['tcp'] = recs[0] if recs else None
            for m in re.finditer(r'cpu t=(\d+)s tailscaled=(\d+)%_of_one_core machine=(\d+)%_of_(\d+)_cores',
                                 tcp.read_text()):
                f['cpu'].append((int(m[1]), int(m[2]), int(m[3]), int(m[4])))
        for u in sorted(d.glob('udp_*.txt')):
            f['udp'] += [r for r in read_jsonl(u) if r.get('test') == 'udp_up']
        floods.append(f)
    return floods


def read_sessions(data):
    out = []
    for d in find(data, '*'):
        if d.is_dir() and re.fullmatch(r'\d{8}-\d{6}', d.name) and (d / 'results.jsonl').exists():
            recs = read_jsonl(d / 'results.jsonl')
            out.append({'dir': d.name, 't0': stamp_epoch(*d.name.split('-')), 'recs': recs})
    return out


def read_modem(data):
    snaps = []
    for p in find(data, 'modem-*.txt'):
        t = p.read_text(errors='replace')
        s = {'file': p.name, 'time': re.sub(r'(\d\d)(\d\d)(\d\d)', r'\1:\2:\3', p.stem.split('-')[1])}
        if m := re.search(r'^Quectel\s*\n(\S+)\s*\nRevision: (\S+)', t, re.M):
            s['model'], s['fw'] = m[1], m[2]
        if m := re.search(r'\+COPS: \d+,\d+,"([^"]+)"', t):
            s['operator'] = m[1]
        if m := re.search(r'\+QENG: "servingcell","(\w+)","NR5G-SA","(\w+)",(.*)', t):
            f = m[3].split(',')
            s.update(state=m[1], rat='NR5G-SA', duplex=m[2], arfcn=f[5], band=f'n{f[6]}',
                     rsrp=int(f[8]), rsrq=int(f[9]), sinr=int(f[10]))
        s['carriers'] = len(re.findall(r'\+QCAINFO: "(?:PCC|SCC)"', t))
        if m := re.search(r'\+QRSRP: ([-\d,]+),(\w+)', t):
            s['rsrp_ports'] = [int(x) for x in m[1].split(',')]
        temps = [int(x) for x in re.findall(r'\+QTEMP:"[^"]+","(-?\d+)"', t)]
        temps = [x for x in temps if 0 < x < 150]
        s['temp_max'] = max(temps) if temps else None
        snaps.append(s)
    return snaps


def parse_can_stats(text):
    """RX counters per interface from `ip -s link` output."""
    out = {}
    for m in re.finditer(r'(can\d)[:\s].*?RX:\s+bytes\s+packets\s+errors\s+dropped.*?\n\s*(\d+)\s+(\d+)\s+(\d+)\s+(\d+)',
                         text, re.S):
        out[m[1]] = {'packets': int(m[3]), 'errors': int(m[4]), 'dropped': int(m[5])}
    up = re.search(r'up\s+(?:(\d+) min|(\d+):(\d+))', text)
    if up:
        out['uptime_min'] = int(up[1]) if up[1] else int(up[2]) * 60 + int(up[3])
    return out


def read_can(data, sessions):
    can = {'buses': {}, 'stats': [], 'irq': {}, 'lan': [], 'clock': None, 'parent': {}}
    for d in find(data, 'can-net-*'):
        ids = d / 'can_ids.txt'
        if ids.exists():
            bus = None
            for line in ids.read_text().splitlines():
                m = re.match(r'(can\d): (\d+) frames/s, (\d+) ids .*est bus load ([\d.]+)% of (\d+) bit/s', line)
                if m:
                    bus = m[1]
                    can['buses'][bus] = {'fps': int(m[2]), 'ids': int(m[3]), 'ext': 0,
                                         'load': float(m[4]), 'bitrate': int(m[5])}
                elif bus and re.match(r'\s+0x[0-9A-F]{8} ', line):
                    can['buses'][bus]['ext'] += 1
        net = d / 'can_net.txt'
        if net.exists():
            t = net.read_text(errors='replace')
            for m in re.finditer(r'state (\S+) restart-ms \d+ bitrate (\d+)\s+<- (can\d)', t):
                can['buses'].setdefault(m[3], {}).update(state=m[1])
            for m in re.finditer(r'(can\d) frames_per_s=\d+.*?\n.*?bus-off\s*\n\s*(\d+)\s+(\d+)', t, re.S):
                can['buses'].setdefault(m[1], {}).update(bus_errors=int(m[3]))
            for m in re.finditer(r'^(192\.168\.\d+\.\d+) (?:lladdr \S+ )?(\w+)', t, re.M):
                can['lan'].append((m[1], m[2]))
            if m := re.search(r'System clock synchronized: (\w+)', t):
                can['clock'] = m[1]
    for s in sessions:
        for r in s['recs']:
            if r.get('test') == 'context' and r.get('can'):
                st = parse_can_stats(r['can'] + '\n' + r.get('uptime', ''))
                can['stats'].append((clock(s['t0']), st))
                for m in re.finditer(r'(can\d):.*?parentdev (\S+)', r['can'], re.S):
                    can['parent'][m[2]] = m[1]
    for p in find(data, 'can-stats-*.txt'):
        t = re.sub(r'== (can\d)', r'\1:', p.read_text(errors='replace'))
        st = parse_can_stats(t)
        hhmmss = p.stem.split('-')[2]
        can['stats'].append((f'{hhmmss[:2]}:{hhmmss[2:4]}:{hhmmss[4:]}', st))
    for p in find(data, 'bevo-extra-*.txt'):
        for m in re.finditer(r'^\s*([\d.]+)\s+[\d.]+\s+\d+\s+irq/\d+-(spi\d\.\d)', p.read_text(), re.M):
            can['irq'][can['parent'].get(m[2], m[2])] = float(m[1])
    return can


# ---------------------------------------------------------------- analysis

def outages(probes):
    out, run = [], []
    for p in probes:
        if p.recv is None:
            run.append(p)
            continue
        if run and run[-1].sent - run[0].sent >= OUTAGE_MIN_S:
            out.append(Window('BEVO unreachable', 'outage', run[0].sent, p.sent))
        run = []
    if run and run[-1].sent - run[0].sent >= OUTAGE_MIN_S:
        out.append(Window('BEVO unreachable', 'outage', run[0].sent, run[-1].sent))
    return out


def rejoin(i, o, probes):
    """The disturbed time after BEVO comes back: losses and queued, late replies."""
    bad = [p.sent for p in probes if o.t1 <= p.sent < o.t1 + REJOIN_S
           and (p.recv is None or p.rtt_ms > LATE_MS)]
    return Window(f'Rejoin {i}', 'rejoin', o.t1, (max(bad) if bad else o.t1) + REJOIN_PAD_S)


def ping_stats(probes, t0, t1):
    inside = [p for p in probes if t0 <= p.sent < t1]
    if not inside:
        return None
    rtts = [p.rtt_ms for p in inside if p.rtt_ms is not None]
    arr = sorted(p.recv for p in probes if p.recv is not None and t0 <= p.recv < t1)
    gaps = [b - a for a, b in zip(arr, arr[1:], strict=False)]
    lost = sum(p.recv is None for p in inside)
    return {'sent': len(inside), 'lost': lost, 'loss_pct': 100.0 * lost / len(inside),
            'p50': pct(rtts, 50), 'p90': pct(rtts, 90), 'p99': pct(rtts, 99),
            'max': max(rtts) if rtts else None, 'max_gap_ms': 1000 * max(gaps) if gaps else None,
            'gaps': gaps}


def classify(t, wins):
    """The category of a probe sent at t. The first match in this order wins."""
    order = ('outage', 'rejoin', 'flood_tcp', 'flood_udp', 'burst', 'run')
    for kind in order:
        if any(w.kind == kind and w.t0 <= t < w.t1 for w in wins):
            return kind
    return 'rest'


def gaps_by_kind(probes, wins):
    """Time between consecutive replies, as a heartbeat receiver on hil sees it.

    A gap takes the category of the probe that ends it. A gap across an
    outage is the outage itself, not a link gap, so it gets "outage".
    """
    outs = [w for w in wins if w.kind == 'outage']
    got = sorted((p.recv, p.sent) for p in probes if p.recv is not None)
    out = []
    for (a, _), (b, sent) in zip(got, got[1:], strict=False):
        kind = 'outage' if any(a < o.t1 and b > o.t0 for o in outs) else classify(sent, wins)
        out.append((kind, b - a))
    return out


def stats_of(subset, gaps):
    """Ping numbers for a set of probes and the reply gaps that belong to it."""
    if not subset:
        return None
    rtts = [p.rtt_ms for p in subset if p.rtt_ms is not None]
    lost = sum(p.recv is None for p in subset)
    return {'sent': len(subset), 'lost': lost, 'loss_pct': 100.0 * lost / len(subset),
            'p50': pct(rtts, 50), 'p90': pct(rtts, 90), 'p99': pct(rtts, 99),
            'max': max(rtts) if rtts else None, 'max_gap_ms': 1000 * max(gaps) if gaps else None,
            'gaps': gaps}


GAP_GROUPS = [  # (label, kinds, colour, line style)
    ('Rejoin after an outage', ('rejoin',), INK2, '--'),
    ('TCP flood, moving', ('flood_tcp',), ORANGE, '-'),
    ('UDP stream 2 to 8 Mbit/s', ('burst', 'flood_udp'), AQUA, '-'),
    ('Marked runs, no test stream', ('run',), BLUE, '-'),
    ('All other time', ('rest',), VIOLET, ':'),
]


def gap_groups(probes, wins):
    groups = {g[0]: [] for g in GAP_GROUPS}
    for kind, gap in gaps_by_kind(probes, wins):
        for label, kinds, _, _ in GAP_GROUPS:
            if kind in kinds:
                groups[label].append(gap)
    return groups


# ---------------------------------------------------------------- figures

def style(ax):
    ax.grid(True, color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)
    for s in ('top', 'right'):
        ax.spines[s].set_visible(False)
    for s in ('left', 'bottom'):
        ax.spines[s].set_color(INK2)
    ax.tick_params(colors=INK2, labelsize=8)


def fig_timeline(plt, probes, wins, path):
    import matplotlib.dates as mdates
    to_dt = lambda t: dt.datetime.fromtimestamp(t, TZ)  # noqa: E731 local helper
    fig, ax = plt.subplots(figsize=(9, 3.4), dpi=110)
    style(ax)
    span_style = {'run': (BLUE, 0.10), 'burst': (AQUA, 0.30), 'flood_tcp': (ORANGE, 0.30),
                  'flood_udp': (VIOLET, 0.20), 'outage': (OUTAGE, 0.6)}
    tops = {'run': 1.02, 'burst': 1.10, 'flood_tcp': 1.02, 'flood_udp': 1.10, 'outage': 1.02}
    for w in wins:
        if w.kind not in span_style:
            continue
        c, a = span_style[w.kind]
        ax.axvspan(to_dt(w.t0), to_dt(w.t1), color=c, alpha=a, linewidth=0)
        text = {'outage': 'BEVO off\nthe tailnet', 'flood_tcp': 'TCP', 'flood_udp': 'UDP'}.get(w.kind, w.label)
        ax.text(to_dt((w.t0 + w.t1) / 2), tops[w.kind], text, transform=ax.get_xaxis_transform(),
                ha='center', va='bottom', fontsize=7, color=INK)
    ok = [p for p in probes if p.rtt_ms is not None]
    ax.scatter([to_dt(p.recv) for p in ok], [p.rtt_ms for p in ok], s=1.5, color=INK, linewidths=0)
    lost = [p for p in probes if p.recv is None and not any(w.kind == 'outage' and w.t0 <= p.sent <= w.t1
                                                             for w in wins)]
    ax.plot([to_dt(p.sent) for p in lost], [9000] * len(lost), '|', color='#c8102e', markersize=6)
    ax.set_yscale('log')
    ax.set_ylim(25, 12000)
    ax.set_ylabel('Ping RTT, hil to BEVO (ms)', fontsize=8, color=INK)
    ax.xaxis.set_major_formatter(mdates.DateFormatter('%H:%M', tz=TZ))
    ax.set_xlabel('Time (CST)', fontsize=8, color=INK)
    ax.text(0.005, -0.22, '| at the top = lost probe (outside outages)', transform=ax.transAxes,
            fontsize=7, color='#c8102e', ha='left')
    ax.text(0.995, -0.22, 'Shading: Runs (blue), 2 Mbit/s bursts B1 to B4 (aqua), '
            'flood lap TCP (orange) then UDP (violet)', transform=ax.transAxes, fontsize=7,
            color=INK2, ha='right')
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def fig_gaps(plt, groups, path):
    fig, ax = plt.subplots(figsize=(7, 3.6), dpi=110)
    style(ax)
    for label, _, colour, ls in GAP_GROUPS:
        g = sorted(1000 * x for x in groups[label])
        if not g:
            continue
        n = len(g)
        ax.step(g, [1 - i / n for i in range(n)], where='post', color=colour, linestyle=ls,
                linewidth=1.6, label=f'{label} ({n:,} gaps, max {g[-1]:,.0f} ms)')
    for x, name in ((500, '0.5 s'), (1000, '1 s')):
        ax.axvline(x, color=INK2, linewidth=0.8, linestyle=(0, (2, 2)))
        ax.text(x * 1.05, 1e-4, name, fontsize=7, color=INK2)
    ax.set_xscale('log')
    ax.set_yscale('log')
    ax.set_xlim(30, 3000)
    ax.set_ylim(5e-5, 1.5)
    ax.set_xlabel('Time between replies at hil (ms); probes every 50 ms', fontsize=8, color=INK)
    ax.set_ylabel('Fraction of gaps longer', fontsize=8, color=INK)
    ax.legend(fontsize=7, frameon=False, loc='upper right')
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def fig_tcp(plt, sessions, floods, path):
    fig, (ax, ax2) = plt.subplots(2, 1, figsize=(7, 4.4), dpi=110, sharex=True,
                                  gridspec_kw={'height_ratios': [2.2, 1]})
    style(ax)
    style(ax2)
    series = []
    for s in sessions[:1]:
        for r in s['recs']:
            if r.get('test') == 'tcp_up':
                series.append(('Parked, BEVO to hil', r['bins_mbps'], BLUE, '-'))
            if r.get('test') == 'tcp_down':
                series.append(('Parked, hil to BEVO', r['bins_mbps'], AQUA, '--'))
    for f in floods:
        if f['tcp']:
            series.append(('Moving (flood lap), BEVO to hil', f['tcp']['bins_mbps'], ORANGE, '-'))
    for label, bins, colour, ls in series:
        ax.step([0.5 * i for i in range(len(bins))], bins, where='post', color=colour, linestyle=ls,
                linewidth=1.6, label=label)
    ax.set_ylabel('Throughput, 0.5 s bins\n(Mbit/s)', fontsize=8, color=INK)
    ax.set_ylim(0, 27)
    ax.legend(fontsize=7, frameon=False, loc='center right', bbox_to_anchor=(1.0, 0.5))
    for f in floods[:1]:
        if f['cpu']:
            t = [k - CPU_LEAD_S for k, _, _, _ in f['cpu']]
            ax2.plot(t, [c for _, c, _, _ in f['cpu']], color=ORANGE, linewidth=1.6, marker='o',
                     markersize=3, label='tailscaled, % of one core')
            ax2.plot(t, [m for _, _, m, _ in f['cpu']], color=INK2, linewidth=1.2, linestyle='--',
                     label=f'whole BEVO, % of {f["cpu"][0][3]} cores')
    ax2.set_ylabel('BEVO CPU\nduring flood (%)', fontsize=8, color=INK)
    ax2.set_ylim(0, 60)
    ax2.set_xlabel('Time from TCP start (s); the sender stops at 15 s', fontsize=8, color=INK)
    ax2.legend(fontsize=7, frameon=False, loc='upper right', ncol=2)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


# ---------------------------------------------------------------- tables

def build(data):
    sessions = read_sessions(data)
    markers = read_markers(data / 'markers.txt')
    bursts = read_bursts(data)
    floods = read_floods(data, markers)
    probes = []
    for p in find(data, 'pinglog-*.txt'):
        probes += read_pinglog(p)
    probes.sort(key=lambda p: p.sent)
    outs = outages(probes)
    rejoins = [rejoin(i, o, probes) for i, o in enumerate(outs, 1) if probes and o.t1 < probes[-1].sent]
    wins = sorted(markers + bursts + outs + rejoins, key=lambda w: w.t0)
    return {'sessions': sessions, 'markers': markers, 'bursts': bursts, 'floods': floods,
            'probes': probes, 'outages': outs, 'rejoins': rejoins, 'wins': wins,
            'modem': read_modem(data), 'can': read_can(data, sessions)}


def tables(r):
    T, rows_csv = {}, []
    probes, wins = r['probes'], r['wins']

    # Timeline of the day.
    ev = [(s['t0'], f'Parked test set ({s["dir"]})') for s in r['sessions']]
    ev += [(w.t0, f'{w.label} start') for w in r['markers']] + [(w.t1, f'{w.label} end') for w in r['markers']]
    ev += [(w.t0, f'{w.label}: {w.data["rate_target_mbps"]:g} Mbit/s UDP for {w.data["seconds"]:g} s')
           for w in r['bursts']]
    for o in r['outages']:
        at_start = probes and o.t0 <= probes[0].sent
        ev.append((o.t0, f'No reply from BEVO yet, for {o.t1 - o.t0:.0f} s' if at_start
                   else f'BEVO stops answering ping, for {o.t1 - o.t0:.0f} s'))
        ev.append((o.t1, 'BEVO answers'))
    if probes:
        ev.append((probes[0].sent - 1e-3, 'hil starts the 20 Hz ping log'))  # before an outage at the start
        ev.append((probes[-1].sent, 'Ping log ends'))
    T['timeline'] = table(['Time (CST)', 'Event'], [(clock(t), e) for t, e in sorted(ev)])

    # Link: modem and tailnet path.
    rows = []
    for m in r['modem']:
        ports = m.get('rsrp_ports') or []
        rows += [(f'Modem ({m["time"]})', f'Quectel {m.get("model", "?")}, firmware {m.get("fw", "?")}'),
                 ('Network', f'{m.get("operator", "?")}, {m.get("rat", "?")} ({m.get("duplex", "?")}), '
                             f'band {m.get("band", "?")}, ARFCN {m.get("arfcn", "?")}, '
                             f'{m["carriers"]} carrier(s), RRC state {m.get("state", "?")}'),
                 ('Signal', f'RSRP {m.get("rsrp")} dBm, RSRQ {m.get("rsrq")} dB, SINR {m.get("sinr")} dB'),
                 ('RSRP per receive port', ', '.join(f'{x} dBm' for x in ports)
                  + (f' (weakest {max(ports) - min(ports)} dB below strongest)' if ports else '')),
                 ('Modem temperature', fmt(m.get('temp_max'), unit=' °C') + ' (hottest sensor)')]
    for s in r['sessions']:
        for c in (x for x in s['recs'] if x.get('test') == 'context'):
            ping = c.get('tailscale_ping', '')
            via = sorted(set(re.findall(r'via (DERP\(\w+\))', ping)))
            ms = [int(x) for x in re.findall(r' in (\d+)ms', ping)]
            nc = c.get('tailscale_netcheck', '')
            mv = re.search(r'MappingVariesByDestIP: (\w+)', nc)
            near = re.search(r'Nearest DERP: (\w[\w ]*)', nc)
            rows += [(f'Tailnet path ({clock(s["t0"])})',
                      f'{", ".join(via) or "direct"}, '
                      + ('no direct connection' if 'direct connection not established' in ping else 'direct')
                      + (f', tailscale ping {min(ms)} to {max(ms)} ms' if ms else '')),
                     ('NAT', f'MappingVariesByDestIP {mv[1] if mv else "?"} (true = symmetric NAT), '
                             f'nearest DERP {near[1].strip() if near else "?"}'),
                     ('BEVO uptime at test start', c.get('uptime', '').split(',')[0].strip())]
    T['link'] = table(['Item', 'Value'], rows)

    # Parked test sets.
    rows = []
    for s in r['sessions']:
        for x in s['recs']:
            t = x.get('test')
            if t == 'rtt':
                rows.append((clock(s['t0']), 'UDP echo RTT, BEVO to hil, '
                             f'{x["hz"]:g} Hz for {x["seconds"]:g} s',
                             f'p50 {x["rtt_ms"]["50"]} / p90 {x["rtt_ms"]["90"]} / p99 {x["rtt_ms"]["99"]} / '
                             f'max {x["rtt_ms"]["max"]} ms, loss {x["loss_pct"]:g}%, '
                             f'longest reply gap {x["max_reply_gap_ms"]} ms'))
            elif t == 'cloudflare':
                rows.append((clock(s['t0']), 'Cloudflare speed test, raw cellular (no Tailscale), one HTTPS stream',
                             f'down {x["down_mbps"]:.0f} Mbit/s, up {x["up_mbps"]:.0f} Mbit/s'))
            elif t in ('tcp_up', 'tcp_down'):
                d = 'BEVO to hil' if t == 'tcp_up' else 'hil to BEVO'
                rows.append((clock(s['t0']), f'TCP through Tailscale, {d}, {x["seconds"]:g} s',
                             f'steady median {x["mbps_steady_median"]:.1f} Mbit/s, mean {x["mbps_mean"]:.1f}'))
            elif t == 'udp_up':
                rows.append((clock(s['t0']), f'UDP through Tailscale, BEVO to hil, '
                             f'{x["rate_target_mbps"]:g} Mbit/s for {x["seconds"]:g} s',
                             f'loss {x["loss_pct"]:g}%, jitter {x["jitter_ms"]:.1f} ms, '
                             f'longest gap {x["max_gap_ms"]:.0f} ms'))
            if t and t != 'context':
                rows_csv.append({'time_cst': clock(s['t0']), 'kind': 'parked', 'test': t,
                                 'rate_target_mbps': x.get('rate_target_mbps'), 'seconds': x.get('seconds'),
                                 'loss_pct': x.get('loss_pct'), 'jitter_ms': x.get('jitter_ms'),
                                 'max_gap_ms': x.get('max_gap_ms') or x.get('max_reply_gap_ms'),
                                 'rtt_p50_ms': (x.get('rtt_ms') or {}).get('50'),
                                 'rtt_p99_ms': (x.get('rtt_ms') or {}).get('99'),
                                 'rtt_max_ms': (x.get('rtt_ms') or {}).get('max'),
                                 'mbps': x.get('mbps_steady_median') or x.get('up_mbps')})
    T['parked'] = table(['Start (CST)', 'Test', 'Result'], rows)

    # UDP streams while the car moves, with the ping RTT in the same window.
    rows = []
    streams = [(w.label, w.t0, w.data) for w in r['bursts']]
    for f in r['floods']:
        # Only the window end is marked. netprobe waits 1.5 s after each stream
        # for the server's count, so count back from the end.
        t_end, starts = (f['udp_win'].t1 if f['udp_win'] else None), []
        for u in reversed(f['udp']):
            t_end = t_end - UDP_TAIL_S - u['seconds'] if t_end else None
            starts.append(t_end)
        streams += [('Flood lap', t0, u) for t0, u in zip(reversed(starts), f['udp'], strict=True)]
    for label, t0, u in streams:
        ps = ping_stats(probes, t0, t0 + u['seconds']) if t0 else None
        inside = ', '.join(w.label for w in r['markers'] if w.kind == 'run' and t0 and w.t0 <= t0 < w.t1)
        rows.append((label, clock(t0) if t0 else 'n/a', inside or 'outside the marked runs',
                     f'{u["rate_target_mbps"]:g}', f'{u["seconds"]:g}', f'{u["sent"]:,}', f'{u["loss_pct"]:g}',
                     f'{u["jitter_ms"]:.1f}', f'{u["max_gap_ms"]:.0f}',
                     f'{fmt(ps["p50"])} / {fmt(ps["p99"])}' if ps else 'n/a'))
        rows_csv.append({'time_cst': clock(t0) if t0 else '', 'kind': 'moving', 'test': 'udp_up', 'label': label,
                         'rate_target_mbps': u['rate_target_mbps'], 'seconds': u['seconds'],
                         'sent': u['sent'], 'lost': u['sent'] - u['received'], 'loss_pct': u['loss_pct'],
                         'jitter_ms': u['jitter_ms'], 'max_gap_ms': u['max_gap_ms'],
                         'rtt_p50_ms': ps and ps['p50'], 'rtt_p99_ms': ps and ps['p99']})
    T['streams'] = table(['Stream', 'Start (CST)', 'During', 'Rate (Mbit/s)', 'Length (s)', 'Packets',
                          'Loss (%)', 'Jitter (ms)', 'Longest gap (ms)', 'Ping RTT p50 / p99 (ms)'], rows)

    # Ping per window, then per category over the whole log.
    rows = []
    for w in wins:
        if w.kind == 'outage':
            continue
        ps = ping_stats(probes, w.t0, w.t1)
        if not ps:
            continue
        rows.append(ping_row(w.label, clock(w.t0), w.t1 - w.t0, ps))
        rows_csv.append(ping_csv(w.label, clock(w.t0), w.t1 - w.t0, ps))
    kinds = [(p, classify(p.sent, wins)) for p in probes]
    gk = gaps_by_kind(probes, wins)
    for label, sel in (('All 2 Mbit/s bursts', ('burst',)),
                       ('No test traffic (no stream, flood or rejoin)', ('run', 'rest')),
                       ('All time BEVO answered, rejoins left out',
                        ('flood_tcp', 'flood_udp', 'burst', 'run', 'rest'))):
        ps = stats_of([p for p, k in kinds if k in sel], [g for k, g in gk if k in sel])
        if ps:
            rows.append(ping_row(label, 'several', ps['sent'] * PING_INTERVAL_S, ps))
            rows_csv.append(ping_csv(label, '', ps['sent'] * PING_INTERVAL_S, ps))
    T['ping'] = table(['Window', 'Start (CST)', 'Length (s)', 'Probes', 'Lost', 'Loss (%)', 'RTT p50 (ms)',
                       'p90', 'p99', 'max', 'Longest reply gap (ms)'], rows)

    # Outages and what the link does when BEVO comes back.
    rows = []
    for o in r['outages']:
        after = [p for p in probes if o.t1 <= p.sent < o.t1 + REJOIN_S]
        lost = [p for p in after if p.recv is None]
        first = min((p.recv for p in after if p.recv is not None), default=None)
        rows.append((clock(o.t0), clock(o.t1), f'{o.t1 - o.t0:.0f}',
                     f'{sum(o.t0 <= p.sent < o.t1 and p.recv is None for p in probes):,}',
                     f'{first - o.t1:.1f}' if first else 'n/a',
                     fmt(max((p.rtt_ms for p in after if p.rtt_ms is not None), default=None)),
                     f'{len(lost)} ({100 * len(lost) / len(after):.1f}%)' if after else 'n/a',
                     f'{lost[-1].sent - o.t1:.1f}' if lost else 'none'))
    T['outages'] = table(['No reply from (CST)', 'First answered probe sent (CST)', 'Length (s)', 'Probes lost',
                          'First reply arrives after (s)', 'Oldest reply, RTT (ms)',
                          f'Lost in the next {REJOIN_S:.0f} s', 'Last loss after (s)'], rows)

    # Heartbeat timeouts: reply gaps longer than each candidate timeout.
    rows = []
    for w in r['markers']:
        if w.kind == 'run':
            gaps = ping_stats(probes, w.t0, w.t1)['gaps']
            rows.append((w.label, f'{len(gaps):,}', *[str(sum(g > th for g in gaps)) for th in TIMEOUTS_S]))
    for label, sel in (('Rejoins (see the outage table)', ('rejoin',)),
                       ('All time BEVO answered', ('rejoin', 'flood_tcp', 'flood_udp', 'burst', 'run', 'rest'))):
        gaps = [g for k, g in gk if k in sel]
        rows.append((label, f'{len(gaps):,}', *[str(sum(g > th for g in gaps)) for th in TIMEOUTS_S]))
    outs = [g for k, g in gk if k == 'outage']
    rows.append(('Gaps across an outage (BEVO off the tailnet)', f'{len(outs):,}',
                 *[str(sum(g > th for g in outs)) for th in TIMEOUTS_S]))
    T['timeouts'] = table(['Window', 'Reply gaps', *[f'> {th:g} s' for th in TIMEOUTS_S]], rows)

    # TCP flood.
    rows = []
    for f in r['floods']:
        x = f['tcp']
        if not x:
            continue
        bins = x['bins_mbps']
        high = [0.5 * i for i, b in enumerate(bins) if b >= 20]
        tail = bins[-11:-1]
        during = [c for k, c, _, _ in f['cpu'] if CPU_LEAD_S + 1 < k <= CPU_LEAD_S + x['seconds'] + 1]
        mach = [m for k, _, m, _ in f['cpu'] if CPU_LEAD_S + 1 < k <= CPU_LEAD_S + x['seconds'] + 1]
        idle = [m for k, _, m, _ in f['cpu'] if k <= CPU_LEAD_S]
        ps = ping_stats(probes, f['tcp_win'].t0, f['tcp_win'].t1) if f['tcp_win'] else None
        rows += [('Start (CST)', clock(f['tcp_win'].t0) if f['tcp_win'] else f['dir']),
                 ('Mean over the transfer', f'{x["mbps_mean"]:.1f} Mbit/s'),
                 ('Highest 0.5 s bin', f'{x["mbps_max_bin"]:.1f} Mbit/s'),
                 ('Time at 20 Mbit/s or more', f'{0.5 * len(high):.1f} s, between {min(high):.1f} and '
                                               f'{max(high) + 0.5:.1f} s' if high else 'none'),
                 ('Last 5 s of bins', f'{min(tail):.1f} to {max(tail):.1f} Mbit/s'),
                 ('tailscaled CPU while sending', f'{min(during)} to {max(during)}% of one core' if during else 'n/a'),
                 ('Whole BEVO CPU', f'{min(idle)} to {max(idle)}% of {f["cpu"][0][3]} cores before, '
                                    f'{min(mach)} to {max(mach)}% during' if mach and idle else 'n/a'),
                 ('Ping RTT in the marker window', f'p50 {fmt(ps["p50"])}, p90 {fmt(ps["p90"])}, p99 {fmt(ps["p99"])}, '
                                                   f'max {fmt(ps["max"])} ms, {ps["lost"]} of {ps["sent"]} lost, '
                                                   f'longest reply gap {fmt(ps["max_gap_ms"])} ms' if ps else 'n/a')]
    T['flood'] = table(['Item', 'Value'], rows)

    # CAN.
    c = r['can']
    rows = []
    for bus, b in sorted(c['buses'].items()):
        drops = ', '.join(f'{st[bus]["dropped"]:,} of {st[bus]["packets"]:,} at {t}'
                          + (f' (up {st["uptime_min"]} min)' if 'uptime_min' in st else '')
                          for t, st in c['stats'] if bus in st)
        rows.append((bus, fmt(b.get('bitrate'), unit=' bit/s'), b.get('state', '?'), fmt(b.get('bus_errors')),
                     fmt(b.get('fps')), f'{b.get("ids", "?")} ({b.get("ext", 0)} extended)',
                     fmt(b.get('load'), 1, '%'), drops or 'n/a', fmt(c['irq'].get(bus), 1, '%')))
    T['can'] = table(['Bus', 'Bitrate', 'State', 'Bus errors', 'Frames/s', 'IDs', 'Estimated load',
                      'RX dropped', 'SPI IRQ thread CPU (% of one core)'], rows)
    T['lan'] = table(['Car LAN address', 'Neighbour state on BEVO eth0'], c['lan'])
    return T, rows_csv


def ping_row(label, start, length, ps):
    return (label, start, f'{length:.0f}', f'{ps["sent"]:,}', f'{ps["lost"]:,}', f'{ps["loss_pct"]:.2f}',
            fmt(ps['p50']), fmt(ps['p90']), fmt(ps['p99']), fmt(ps['max']), fmt(ps['max_gap_ms']))


def ping_csv(label, start, length, ps):
    return {'time_cst': start, 'kind': 'ping', 'test': 'ping_20hz', 'label': label, 'seconds': round(length, 1),
            'sent': ps['sent'], 'lost': ps['lost'], 'loss_pct': round(ps['loss_pct'], 3),
            'rtt_p50_ms': ps['p50'], 'rtt_p99_ms': ps['p99'], 'rtt_max_ms': ps['max'],
            'max_gap_ms': ps['max_gap_ms'] and round(ps['max_gap_ms'], 1)}


CSV_FIELDS = ['time_cst', 'kind', 'test', 'label', 'rate_target_mbps', 'seconds', 'sent', 'lost', 'loss_pct',
              'rtt_p50_ms', 'rtt_p99_ms', 'rtt_max_ms', 'max_gap_ms', 'jitter_ms', 'mbps']


def update_readme(path, blocks):
    text = path.read_text(encoding='utf-8')
    for name, body in blocks.items():
        pat = re.compile(rf'(<!-- begin report: {name} -->\n)(?:.*?\n)?(<!-- end report: {name} -->)', re.S)
        text, n = pat.subn(lambda m, body=body: m[1] + '\n' + body + '\n\n' + m[2], text)
        if n == 0:
            print(f'note: README has no "{name}" block', file=sys.stderr)
    path.write_text(text, encoding='utf-8', newline='\n')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('data', type=Path, help='the campaign data folder')
    ap.add_argument('--print', action='store_true', help='print the tables only and change no file')
    a = ap.parse_args()
    r = build(a.data)
    T, rows_csv = tables(r)
    if a.print:
        for name, body in T.items():
            print(f'## {name}\n\n{body}\n')
        return 0
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    plt.rcParams.update({'font.family': 'DejaVu Sans', 'text.color': INK, 'axes.labelcolor': INK})
    figs = HERE / 'figures'
    figs.mkdir(exist_ok=True)
    fig_timeline(plt, r['probes'], r['wins'], figs / 'ping_timeline.png')
    fig_gaps(plt, gap_groups(r['probes'], r['wins']), figs / 'reply_gaps.png')
    fig_tcp(plt, r['sessions'], r['floods'], figs / 'tcp_flood.png')
    with open(HERE / 'results.csv', 'w', newline='\n', encoding='utf-8') as fh:
        w = csv.DictWriter(fh, CSV_FIELDS, extrasaction='ignore', lineterminator='\n')
        w.writeheader()
        for row in rows_csv:
            w.writerow({k: (round(v, 3) if isinstance(v, float) else v) for k, v in row.items()})
    update_readme(HERE / 'README.md', T)
    print(f'wrote {figs}, results.csv and the README tables; '
          f'{len(r["probes"]):,} probes, {len(r["wins"])} windows')
    return 0


if __name__ == '__main__':
    sys.exit(main())

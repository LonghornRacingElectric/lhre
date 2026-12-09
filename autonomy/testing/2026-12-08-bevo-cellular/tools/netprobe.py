#!/usr/bin/env python3
"""Measure a network link with the Python standard library only.

Use it to measure BEVO's cellular uplink without installing anything on BEVO.

Run the server on the far end (for example hil):
    python3 netprobe.py server --port 5299

Run the client on BEVO:
    python3 netprobe.py context --peer hil
    python3 netprobe.py rtt --peer hil --hz 20 --seconds 120
    python3 netprobe.py tcp-up --peer hil --seconds 15
    python3 netprobe.py tcp-down --peer hil --seconds 15
    python3 netprobe.py udp-up --peer hil --rates 1,2,4,8,16 --seconds 10
    python3 netprobe.py cloudflare --down-mb 25 --up-mb 10
    python3 netprobe.py all --peer hil --out results.jsonl

Each subcommand prints a JSON summary. With --out, it also appends the summary to a JSON
Lines file. Rates are in Mbit/s (10^6 bit/s). Times are in ms unless the name says otherwise.
"""
import argparse
import json
import os
import socket
import socketserver
import statistics
import struct
import subprocess
import sys
import threading
import time
import urllib.request

PORT = 5299
UDP_HDR = struct.Struct('!IIQ')  # run id, sequence, send time (ns, sender clock)
ECHO_HDR = struct.Struct('!IQ')  # sequence, send time (ns, sender perf counter)
CHUNK = 64 * 1024
BIN_S = 0.5


def mbps(nbytes, seconds):
    return nbytes * 8 / 1e6 / seconds if seconds > 0 else 0.0


def pct(values, p):
    if not values:
        return None
    s = sorted(values)
    k = min(len(s) - 1, max(0, round(p / 100 * (len(s) - 1))))
    return s[k]


# ---------------------------------------------------------------- server

class _UdpState:
    def __init__(self):
        self.lock = threading.Lock()
        self.runs = {}

    def record(self, data, addr, sock):
        now = time.time_ns()
        if len(data) == ECHO_HDR.size + 4 and data[:4] == b'ECHO':
            sock.sendto(data, addr)  # RTT probe: echo it back as is
            return
        if len(data) < UDP_HDR.size:
            return
        run, seq, sent = UDP_HDR.unpack_from(data)
        with self.lock:
            r = self.runs.setdefault(run, {'n': 0, 'bytes': 0, 'max_seq': -1, 'first': now,
                                           'last': now, 'prev': None, 'jitter': 0.0,
                                           'max_gap': 0, 'reorder': 0})
            r['n'] += 1
            r['bytes'] += len(data)
            if seq < r['max_seq']:
                r['reorder'] += 1
            r['max_seq'] = max(r['max_seq'], seq)
            if r['prev'] is not None:
                p_now, p_sent = r['prev']
                d = (now - p_now) - (sent - p_sent)
                r['jitter'] += (abs(d) - r['jitter']) / 16.0  # RFC 3550 interarrival jitter
                r['max_gap'] = max(r['max_gap'], now - p_now)
            r['prev'] = (now, sent)
            r['last'] = now


def serve(port):
    udp = _UdpState()
    usock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    usock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 * 1024 * 1024)
    usock.bind(('0.0.0.0', port))

    def udp_loop():
        while True:
            data, addr = usock.recvfrom(65535)
            udp.record(data, addr, usock)

    threading.Thread(target=udp_loop, daemon=True).start()

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            req = json.loads(self.rfile.readline())
            mode = req.get('mode')
            if mode == 'sink':
                bins, t0, total = {}, time.monotonic(), 0
                while True:
                    b = self.rfile.read1(CHUNK) if hasattr(self.rfile, 'read1') else self.request.recv(CHUNK)
                    if not b:
                        break
                    total += len(b)
                    k = int((time.monotonic() - t0) / BIN_S)
                    bins[k] = bins.get(k, 0) + len(b)
                dur = time.monotonic() - t0
                out = {'bytes': total, 'seconds': dur,
                       'bins_mbps': [mbps(bins.get(i, 0), BIN_S) for i in range(int(dur / BIN_S) + 1)]}
                self.wfile.write((json.dumps(out) + '\n').encode())
            elif mode == 'source':
                end = time.monotonic() + float(req.get('seconds', 10))
                buf = os.urandom(CHUNK)
                try:
                    while time.monotonic() < end:
                        self.request.sendall(buf)
                except OSError:
                    pass
            elif mode == 'udpstats':
                with udp.lock:
                    r = udp.runs.pop(int(req['run']), None)
                if r is None:
                    out = {'n': 0}
                else:
                    span = (r['last'] - r['first']) / 1e9
                    out = {'n': r['n'], 'bytes': r['bytes'], 'max_seq': r['max_seq'],
                           'span_s': span, 'jitter_ms': r['jitter'] / 1e6,
                           'max_gap_ms': r['max_gap'] / 1e6, 'reorder': r['reorder']}
                self.wfile.write((json.dumps(out) + '\n').encode())

    class Server(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    print(f'netprobe server on tcp+udp {port}', flush=True)
    with Server(('0.0.0.0', port), Handler) as srv:
        srv.serve_forever()


# ---------------------------------------------------------------- client

def _ctl(peer, port, req, timeout=30):
    s = socket.create_connection((peer, port), timeout=timeout)
    f = s.makefile('rwb')
    f.write((json.dumps(req) + '\n').encode())
    f.flush()
    return s, f


def tcp_up(peer, port, seconds):
    s, f = _ctl(peer, port, {'mode': 'sink'})
    buf = os.urandom(CHUNK)
    t0, sent = time.monotonic(), 0
    while time.monotonic() - t0 < seconds:
        s.sendall(buf)
        sent += len(buf)
    s.shutdown(socket.SHUT_WR)
    s.settimeout(60)
    rep = json.loads(f.readline())
    s.close()
    bins = rep['bins_mbps'][2:-1] or rep['bins_mbps']  # drop slow start and the tail
    return {'test': 'tcp_up', 'seconds': seconds, 'mbps_mean': mbps(rep['bytes'], rep['seconds']),
            'mbps_steady_median': statistics.median(bins) if bins else None,
            'mbps_min_bin': min(bins) if bins else None, 'mbps_max_bin': max(bins) if bins else None,
            'bins_mbps': [round(b, 2) for b in rep['bins_mbps']]}


def tcp_down(peer, port, seconds):
    s, f = _ctl(peer, port, {'mode': 'source', 'seconds': seconds})
    s.settimeout(seconds + 30)
    bins, t0, total = {}, time.monotonic(), 0
    while True:
        b = s.recv(CHUNK)
        if not b:
            break
        total += len(b)
        k = int((time.monotonic() - t0) / BIN_S)
        bins[k] = bins.get(k, 0) + len(b)
    dur = time.monotonic() - t0
    s.close()
    series = [mbps(bins.get(i, 0), BIN_S) for i in range(int(dur / BIN_S) + 1)]
    steady = series[2:-1] or series
    return {'test': 'tcp_down', 'seconds': seconds, 'mbps_mean': mbps(total, dur),
            'mbps_steady_median': statistics.median(steady) if steady else None,
            'mbps_min_bin': min(steady) if steady else None, 'bins_mbps': [round(b, 2) for b in series]}


def udp_up(peer, port, rate_mbps, seconds, size=1200):
    run = int.from_bytes(os.urandom(4), 'big')
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    pad = os.urandom(size - UDP_HDR.size)
    interval = size * 8 / (rate_mbps * 1e6)
    t0 = time.perf_counter()
    seq = 0
    while True:
        t = t0 + seq * interval
        now = time.perf_counter()
        if now - t0 >= seconds:
            break
        if t > now:
            time.sleep(min(t - now, 0.002))
            continue
        s.sendto(UDP_HDR.pack(run, seq, time.time_ns()) + pad, (peer, port))
        seq += 1
    s.close()
    time.sleep(1.5)
    c, f = _ctl(peer, port, {'mode': 'udpstats', 'run': run})
    rep = json.loads(f.readline())
    c.close()
    got = rep.get('n', 0)
    return {'test': 'udp_up', 'rate_target_mbps': rate_mbps, 'seconds': seconds, 'sent': seq,
            'received': got, 'loss_pct': 100.0 * (seq - got) / seq if seq else None,
            'rate_received_mbps': mbps(rep.get('bytes', 0), seconds),
            'jitter_ms': rep.get('jitter_ms'), 'max_gap_ms': rep.get('max_gap_ms'),
            'reorder': rep.get('reorder')}


def rtt(peer, port, hz, seconds):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(0.2)
    sent_at, rtts = {}, {}
    stop = threading.Event()

    def rx():
        while not stop.is_set():
            try:
                data, _ = s.recvfrom(256)
            except (socket.timeout, OSError):
                continue
            now = time.perf_counter_ns()
            if data[:4] == b'ECHO' and len(data) == ECHO_HDR.size + 4:
                seq, t = ECHO_HDR.unpack_from(data, 4)
                rtts[seq] = (now - t) / 1e6

    th = threading.Thread(target=rx, daemon=True)
    th.start()
    n = int(hz * seconds)
    t0 = time.perf_counter()
    for seq in range(n):
        target = t0 + seq / hz
        d = target - time.perf_counter()
        if d > 0:
            time.sleep(d)
        t = time.perf_counter_ns()
        sent_at[seq] = t
        s.sendto(b'ECHO' + ECHO_HDR.pack(seq, t), (peer, port))
    time.sleep(2.0)
    stop.set()
    th.join(1)
    s.close()
    vals = [rtts[k] for k in sorted(rtts)]
    # Heartbeat view: the longest time with no reply, as a receiver of a hz-rate heartbeat sees it.
    arrivals = sorted((sent_at[k] / 1e6 + rtts[k]) for k in rtts)
    gaps = [b - a for a, b in zip(arrivals, arrivals[1:], strict=False)]
    lost = [k for k in range(n) if k not in rtts]
    longest_run, cur = 0, 0
    for k in range(n):
        cur = cur + 1 if k not in rtts else 0
        longest_run = max(longest_run, cur)
    return {'test': 'rtt', 'hz': hz, 'seconds': seconds, 'sent': n, 'received': len(vals),
            'loss_pct': 100.0 * len(lost) / n if n else None,
            'rtt_ms': {p: round(pct(vals, p), 1) for p in (50, 90, 99)} | {'max': round(max(vals), 1) if vals else None},
            'longest_loss_run': longest_run, 'longest_loss_run_ms': round(longest_run * 1000 / hz, 1),
            'max_reply_gap_ms': round(max(gaps), 1) if gaps else None,
            'reply_gap_ms_p99': round(pct(gaps, 99), 1) if gaps else None}


def cloudflare(down_mb, up_mb):
    out = {'test': 'cloudflare'}
    url = f'https://speed.cloudflare.com/__down?bytes={int(down_mb * 1e6)}'
    t0 = time.monotonic()
    n = 0
    ua = {'User-Agent': 'netprobe/1.0'}
    with urllib.request.urlopen(urllib.request.Request(url, headers=ua), timeout=120) as r:
        while True:
            b = r.read(CHUNK)
            if not b:
                break
            n += len(b)
    out['down_mbps'] = mbps(n, time.monotonic() - t0)
    data = os.urandom(int(up_mb * 1e6))
    req = urllib.request.Request('https://speed.cloudflare.com/__up', data=data, method='POST',
                                 headers={'Content-Type': 'application/octet-stream', **ua})
    t0 = time.monotonic()
    with urllib.request.urlopen(req, timeout=120) as r:
        r.read()
    out['up_mbps'] = mbps(len(data), time.monotonic() - t0)
    out['note'] = 'single HTTPS stream, includes connection setup; outside Tailscale'
    return out


def _run(cmd, timeout=20):
    try:
        p = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout, check=False)
        return (p.stdout + p.stderr).strip()[-4000:]
    except Exception as e:  # noqa: BLE001 context capture must never stop the test
        return f'error: {e}'


def context(peer):
    return {'test': 'context', 'time': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
            'hostname': socket.gethostname(),
            'uptime': _run('uptime'),
            'addr': _run('ip -br addr'),
            'route': _run('ip route'),
            'can': _run('ip -details -statistics link show type can'),
            'usb0': _run('cat /sys/class/net/usb0/statistics/rx_bytes /sys/class/net/usb0/statistics/tx_bytes'),
            'tailscale_self': _run('tailscale status --self --peers=false'),
            'tailscale_ping': _run(f'tailscale ping -c 5 {peer}', timeout=40),
            'tailscale_netcheck': _run('tailscale netcheck', timeout=40),
            'iperf3': _run('command -v iperf3 || echo none'),
            'repo': _run('ls -d /home/lhre/Documents/lhre/lhre-2026 /opt/bevo 2>&1')}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('server')
    p.add_argument('--port', type=int, default=PORT)
    for name in ('context', 'rtt', 'tcp-up', 'tcp-down', 'udp-up', 'cloudflare', 'all'):
        p = sub.add_parser(name)
        p.add_argument('--peer', default='hil')
        p.add_argument('--port', type=int, default=PORT)
        p.add_argument('--seconds', type=float, default=None)
        p.add_argument('--hz', type=float, default=20.0)
        p.add_argument('--rates', default='1,2,4,8,16')
        p.add_argument('--down-mb', type=float, default=25.0)
        p.add_argument('--up-mb', type=float, default=10.0)
        p.add_argument('--out', default=None)
    a = ap.parse_args()
    if a.cmd == 'server':
        serve(a.port)
        return
    results = []

    def emit(r):
        results.append(r)
        print(json.dumps(r), flush=True)
        if a.out:
            with open(a.out, 'a') as fh:
                fh.write(json.dumps(r) + '\n')

    rates = [float(x) for x in a.rates.split(',') if x]
    if a.cmd in ('context', 'all'):
        emit(context(a.peer))
    if a.cmd in ('rtt', 'all'):
        emit(rtt(a.peer, a.port, a.hz, a.seconds or 60))
    if a.cmd in ('tcp-up', 'all'):
        emit(tcp_up(a.peer, a.port, a.seconds or 15))
    if a.cmd in ('tcp-down', 'all'):
        emit(tcp_down(a.peer, a.port, a.seconds or 15))
    if a.cmd in ('udp-up', 'all'):
        for r in rates:
            emit(udp_up(a.peer, a.port, r, a.seconds or 10))
    if a.cmd == 'cloudflare':
        emit(cloudflare(a.down_mb, a.up_mb))
    return results


if __name__ == '__main__':
    sys.exit(main() and 0)

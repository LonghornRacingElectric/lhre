#!/usr/bin/env python3
"""Listen only on a CAN interface for a few seconds; print IDs, rates, DLCs and bus load. Sends nothing."""
import collections
import socket
import struct
import sys
import time

iface, secs, bitrate = sys.argv[1], float(sys.argv[2]), int(sys.argv[3])
s = socket.socket(socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW)
s.bind((iface,))
s.settimeout(0.5)
fmt = struct.Struct('=IB3x8s')
ids = collections.Counter()
dlc = {}
ext = 0
bits = 0
t0 = time.monotonic()
while time.monotonic() - t0 < secs:
    try:
        frame = s.recv(16)
    except socket.timeout:
        continue
    can_id, length, _ = fmt.unpack(frame)
    is_ext = bool(can_id & socket.CAN_EFF_FLAG)
    cid = can_id & (socket.CAN_EFF_MASK if is_ext else socket.CAN_SFF_MASK)
    ids[(cid, is_ext)] += 1
    dlc[(cid, is_ext)] = length
    ext += is_ext
    # Classic CAN frame bits before stuffing, plus ~15 % worst-case-ish stuffing average, plus 3 bit interframe.
    bits += ((64 if is_ext else 44) + 8 * length) * 1.15 + 3
dur = time.monotonic() - t0
n = sum(ids.values())
print(f'{iface}: {n / dur:.0f} frames/s, {len(ids)} ids ({ext} extended frames), '
      f'est bus load {100 * bits / dur / bitrate:.1f}% of {bitrate} bit/s')
for (cid, is_ext), c in sorted(ids.items(), key=lambda kv: kv[0]):
    print(f'  0x{cid:0{8 if is_ext else 3}X} dlc={dlc[(cid, is_ext)]} {c / dur:7.1f} Hz')

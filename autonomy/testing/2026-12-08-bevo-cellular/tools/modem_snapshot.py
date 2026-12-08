#!/usr/bin/env python3
"""Read-only Quectel status queries on the AT port. Sends only query commands; changes nothing."""
import os
import subprocess
import sys
import time

import serial

PORT = '/dev/ttyUSB2'
QUERIES = ['ATI', 'AT+COPS?', 'AT+QNWINFO', 'AT+QENG="servingcell"', 'AT+QCAINFO', 'AT+CSQ', 'AT+QRSRP', 'AT+QTEMP']

users = subprocess.run(['fuser', PORT], capture_output=True, text=True, check=False)
print(f'{PORT} in use by: {users.stdout.strip() or "nobody"}', flush=True)
if users.stdout.strip():
    sys.exit('port busy, not touching it')
print('perm ok' if os.access(PORT, os.R_OK | os.W_OK) else 'no permission', flush=True)
with serial.Serial(PORT, 115200, timeout=0.5) as s:
    for q in QUERIES:
        s.reset_input_buffer()
        s.write((q + '\r').encode())
        out, t0 = b'', time.monotonic()
        while time.monotonic() - t0 < 3:
            out += s.read(4096)
            if b'\r\nOK\r\n' in out or b'ERROR' in out:
                break
        text = out.decode(errors='replace').replace('\r', '').strip()
        print(f'> {q}\n{text}\n', flush=True)

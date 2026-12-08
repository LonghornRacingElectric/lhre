#!/usr/bin/env bash
# Read-only: modem status, BEVO headroom while logging, and what the logger records.
echo "--- modem (ModemManager, read-only)"; mmcli -L 2>&1 | head -3
m=$(mmcli -L 2>/dev/null | grep -o -E 'Modem/[0-9]+' | head -1 | cut -d/ -f2)
[ -n "$m" ] && mmcli -m "$m" 2>&1 | grep -E 'model|state|access tech|signal quality|operator name|bands|current modes|registration' | head -12
echo "--- headroom"; uptime; vcgencmd measure_temp; vcgencmd get_throttled; free -m | head -2; nproc
ps -eo pcpu,pmem,rss,comm --sort=-pcpu | head -8
echo "--- logger"
d=/home/lhre/Documents/lhre/lhre-2026/BEVO/loggerd/logs
ls -t "$d" 2>/dev/null | head -3
f=$(ls -t "$d"/*.csv 2>/dev/null | head -1)
[ -n "$f" ] && { echo "latest: $f $(stat -c %s "$f") bytes"; head -1 "$f" | tr ',' '\n' | wc -l; head -1 "$f" | tr ',' '\n' | grep -i -E 'gps|lat|lon|fix|sat|wheel|speed|steer|imu|accel|gyro|yaw|brake|torque|throttle|apps|rpm' | head -60 | tr '\n' ' '; echo; }
echo "--- tmp"; df -h /tmp | tail -1; mount | grep ' /tmp ' | head -1

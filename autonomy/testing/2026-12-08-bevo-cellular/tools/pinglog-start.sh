#!/usr/bin/env bash
# Run on hil: 20 Hz ICMP ping from hil to the car BEVO over the tailnet, timestamped, for up to 4 h.
# It runs on hil only, so it survives BEVO power cycles. Stop it: kill "$(cat "$KIT/pinglog.pid")"
KIT=${KIT:-$HOME/bevo-kit}  # this tools folder, copied to hil
LOG="$KIT/pinglog-$(date +%Y%m%d-%H%M%S).txt"
setsid nohup timeout 4h sudo -n ping -D -O -i 0.05 -W 2 "${BEVO_HOST:-raspberrypi}" > "$LOG" 2>&1 < /dev/null &
echo $! > "$KIT/pinglog.pid"
echo "$LOG"

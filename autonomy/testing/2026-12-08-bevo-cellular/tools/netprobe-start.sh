#!/usr/bin/env bash
# Run on hil: start (or restart) the netprobe server on port 5299, tracked by a pid file.
KIT=${KIT:-$HOME/bevo-kit}  # this tools folder, copied to hil
[ -f "$KIT/netprobe.pid" ] && kill "$(cat "$KIT/netprobe.pid")" 2>/dev/null
setsid nohup python3 "$KIT/netprobe.py" server --port 5299 > "$KIT/netprobe-server.log" 2>&1 < /dev/null &
echo $! > "$KIT/netprobe.pid"

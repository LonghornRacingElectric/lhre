#!/usr/bin/env bash
# While driving: N bursts of a 2 Mbit/s UDP stream from BEVO to hil (camera-video rate), 60 s each,
# GAP s apart. About 15 MB of cellular data per burst. Results in $KIT/results/drive-video-<stamp>/.
KIT=${KIT:-$HOME/bevo-kit}  # this tools folder, copied to hil
B=${BEVO:-lhre@raspberrypi}; PEER=${PEER:-hil}  # tailnet names (MagicDNS)
N=${N:-3}; GAP=${GAP:-240}; RATE=${RATE:-2}
OUT=$KIT/results/drive-video-$(date +%Y%m%d-%H%M%S); mkdir -p "$OUT"
"$KIT/netprobe-start.sh"; sleep 1
for k in $(seq 1 "$N"); do
  echo "== burst $k $(date +%H:%M:%S)" | tee -a "$OUT/console.log"
  scp -q "$KIT/netprobe.py" "$B:/tmp/netprobe.py" 2>>"$OUT/console.log"
  timeout 120 ssh -o BatchMode=yes "$B" "cd /tmp && python3 netprobe.py udp-up --peer $PEER --rates $RATE --seconds 60; rm -f /tmp/netprobe.py" 2>&1 | tee -a "$OUT/console.log"
  [ "$k" -lt "$N" ] && sleep "$GAP"
done
kill "$(cat "$KIT/netprobe.pid")" 2>/dev/null
echo "results in $OUT"

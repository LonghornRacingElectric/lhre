#!/usr/bin/env bash
# One lap: 15 s TCP flood BEVO->hil with tailscaled CPU sampled, then 30 s UDP at 4 and 8 Mbit/s.
# The hil ping log keeps running for heartbeat delay under load. About 90 MB of cellular data.
KIT=${KIT:-$HOME/bevo-kit}  # this tools folder, copied to hil
B=${BEVO:-lhre@raspberrypi}; PEER=${PEER:-hil}  # tailnet names (MagicDNS)
OUT=$KIT/results/flood-$(date +%Y%m%d-%H%M%S); mkdir -p "$OUT"
"$KIT/netprobe-start.sh"; sleep 1
for i in $(seq 1 60); do timeout 12 ssh -o BatchMode=yes -o ConnectTimeout=10 "$B" true 2>/dev/null && break; echo waiting for BEVO; sleep 5; done
timeout 60 scp -q -o ConnectTimeout=10 "$KIT/netprobe.py" "$KIT/cpu_sample.py" "$B:/tmp/"
echo "$(date +%s.%N) $(date +%H:%M:%S) FLOOD START" >> "$KIT/markers.txt"
timeout 90 ssh -o BatchMode=yes "$B" "cd /tmp && (python3 cpu_sample.py 22 > /tmp/cpu.txt &) ; sleep 2; python3 netprobe.py tcp-up --peer $PEER --seconds 15; sleep 6; cat /tmp/cpu.txt" 2>&1 | tee "$OUT/tcp_flood.txt"
echo "$(date +%s.%N) $(date +%H:%M:%S) FLOOD END" >> "$KIT/markers.txt"
sleep 5
timeout 150 ssh -o BatchMode=yes "$B" "cd /tmp && python3 netprobe.py udp-up --peer $PEER --rates 4,8 --seconds 30" 2>&1 | tee "$OUT/udp_4_8.txt"
echo "$(date +%s.%N) $(date +%H:%M:%S) UDP48 END" >> "$KIT/markers.txt"
ssh -o BatchMode=yes "$B" "rm -f /tmp/netprobe.py /tmp/cpu_sample.py /tmp/cpu.txt"
kill "$(cat "$KIT/netprobe.pid")" 2>/dev/null
echo "results in $OUT"

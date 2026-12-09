#!/usr/bin/env bash
# Run on hil: wait for BEVO, then run the read-only CAN, LAN and clock checks once.
KIT=${KIT:-$HOME/bevo-kit}  # this tools folder, copied to hil
B=${BEVO:-lhre@raspberrypi}  # tailnet name (MagicDNS)
OUT=$KIT/results/can-net-$(date +%Y%m%d-%H%M%S); mkdir -p "$OUT"
for i in $(seq 1 720); do
  timeout 15 ssh -o BatchMode=yes -o ConnectTimeout=10 "$B" true 2>/dev/null && break
  sleep 10
done
sleep 20   # let BEVO's services settle after boot
timeout 90 ssh -o BatchMode=yes "$B" "bash -s" < "$KIT/bevo_can_net.sh" > "$OUT/can_net.txt" 2>&1
br0=$(grep -o -E 'bitrate [0-9]+' "$OUT/can_net.txt" | head -1 | cut -d' ' -f2); br1=$(grep -o -E 'bitrate [0-9]+' "$OUT/can_net.txt" | sed -n 2p | cut -d' ' -f2)
scp -q "$KIT/can_ids.py" "$B:/tmp/can_ids.py"
timeout 60 ssh -o BatchMode=yes "$B" "python3 /tmp/can_ids.py can0 10 ${br0:-500000}; python3 /tmp/can_ids.py can1 10 ${br1:-500000}; rm -f /tmp/can_ids.py" > "$OUT/can_ids.txt" 2>&1
echo "done $OUT"

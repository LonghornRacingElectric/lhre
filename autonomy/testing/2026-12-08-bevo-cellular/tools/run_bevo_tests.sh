#!/usr/bin/env bash
# Run from hil. Copies netprobe.py to BEVO's /tmp (nothing installed), runs the test set over
# the tailnet back to hil's netprobe server, and pulls the results to $KIT/results/<stamp>/.
KIT=${KIT:-$HOME/bevo-kit}  # this tools folder, copied to hil
set -u
B=${BEVO:-lhre@raspberrypi}; PEER=${PEER:-hil}  # tailnet names (MagicDNS)
STAMP=$(date +%Y%m%d-%H%M%S)
OUT=$KIT/results/$STAMP
mkdir -p "$OUT"
"$KIT/netprobe-start.sh"; sleep 1
scp -q "$KIT/netprobe.py" "$B:/tmp/netprobe.py"
run() { echo "== $*"; ssh -o BatchMode=yes "$B" "cd /tmp && python3 netprobe.py $* --out /tmp/netprobe-$STAMP.jsonl" 2>&1 | tee -a "$OUT/console.log"; }
run context --peer $PEER
run rtt --peer $PEER --hz 20 --seconds ${RTT_S:-120}
run cloudflare --down-mb ${CF_DOWN_MB:-25} --up-mb ${CF_UP_MB:-10}
run tcp-up --peer $PEER --seconds 15
run tcp-down --peer $PEER --seconds 15
run udp-up --peer $PEER --rates ${RATES:-1,2,4,8,16} --seconds 10
scp -q "$B:/tmp/netprobe-$STAMP.jsonl" "$OUT/results.jsonl"
ssh -o BatchMode=yes "$B" "rm -f /tmp/netprobe.py /tmp/netprobe-$STAMP.jsonl"
echo "results in $OUT"

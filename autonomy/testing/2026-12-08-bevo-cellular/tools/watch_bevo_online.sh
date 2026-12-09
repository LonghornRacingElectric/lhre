#!/usr/bin/env bash
# Poll the team tailnet from hil until a tag:bevo device comes online (max 6 h). Prints which one.
for i in $(seq 1 1440); do
  out=$(ssh -o BatchMode=yes -o ConnectTimeout=10 hil 'tailscale status --json' 2>/dev/null | python -c "
import json,sys
d=json.load(sys.stdin)
for p in d.get('Peer',{}).values():
    if 'tag:bevo' in (p.get('Tags') or []) and p.get('Online'):
        print(p['DNSName'].split('.')[0], p['TailscaleIPs'][0], 'curAddr=' + (p.get('CurAddr') or ''), 'relay=' + (p.get('Relay') or ''))
" 2>/dev/null)
  if [ -n "$out" ]; then echo "$(date '+%H:%M:%S') ONLINE: $out"; exit 0; fi
  sleep 15
done
echo "no tag:bevo device came online in 6 h"

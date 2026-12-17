#!/usr/bin/env bash
# Read-only checks that this BEVO is the one on the car.
for i in can0 can1; do
  a=$(cat /sys/class/net/$i/statistics/rx_packets); sleep 2; b=$(cat /sys/class/net/$i/statistics/rx_packets)
  echo "$i rx_frames_per_s=$(( (b - a) / 2 ))"
done
ip -4 -br addr | grep -v '^lo'
ip route | head -4
systemctl list-units --type=service --state=running --no-pager --plain 2>/dev/null | grep -i -E 'bevo|telem|logsync|tailscale|modem|mqtt' | cut -c1-90
df -h / | tail -1
tr -d '\0' < /proc/device-tree/model; echo
uptime

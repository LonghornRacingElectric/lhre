#!/usr/bin/env bash
# Read-only: CAN bitrate and bus load, car LAN neighbours, clock sync, tools present.
for i in can0 can1; do
  ip -details link show $i | grep -o -E 'bitrate [0-9]+|dbitrate [0-9]+|state [A-Z-]+|restart-ms [0-9]+' | tr '\n' ' '; echo " <- $i"
  f0=$(cat /sys/class/net/$i/statistics/rx_packets); b0=$(cat /sys/class/net/$i/statistics/rx_bytes)
  sleep 5
  f1=$(cat /sys/class/net/$i/statistics/rx_packets); b1=$(cat /sys/class/net/$i/statistics/rx_bytes)
  echo "$i frames_per_s=$(( (f1 - f0) / 5 )) payload_bytes_per_s=$(( (b1 - b0) / 5 ))"
  ip -s -d link show $i | grep -A1 -E 're-started|bus-errors' | head -4
done
echo "--- car LAN neighbours"; ip neigh show dev eth0
echo "--- clock"; timedatectl 2>/dev/null | grep -E 'synchronized|NTP|Local time'; chronyc tracking 2>/dev/null | grep -E 'Reference|System time'
echo "--- tools"; for t in candump cansniffer python3 mmcli qmicli; do printf '%s=%s ' $t "$(command -v $t || echo none)"; done; echo

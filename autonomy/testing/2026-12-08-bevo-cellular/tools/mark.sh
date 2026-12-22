#!/usr/bin/env bash
# Run on hil: append a marker that report.py reads, for example `mark.sh RUN3 START`.
KIT=${KIT:-$HOME/bevo-kit}  # this tools folder, copied to hil
echo "$(date +%s.%N) $(date +%H:%M:%S) $*" >> "$KIT/markers.txt"

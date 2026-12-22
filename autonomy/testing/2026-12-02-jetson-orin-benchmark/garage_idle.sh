#!/usr/bin/env bash
# Garage-idle power on jet-sone: what each runtime lever saves with nothing
# running. Per setting: SETTLE_S, then SAMPLE_S of root tegrastats at 200 ms.
#   base        stock (MAXN, governor, desktop greeter up)
#   emc665      memory clock capped at 665.6 MHz
#   emc204      memory clock capped at 204 MHz (its floor)
#   headless    gdm stopped (no display server)
#   cores4      CPUs 4-11 taken offline at runtime
#   combo       emc204 + headless + cores4
#   base_end    stock again, as a drift check
# Everything is restored on exit. Results: ~/garage-idle/.
set -uo pipefail
OUT=$HOME/garage-idle
mkdir -p "$OUT"
EMC=/sys/class/devfreq/bwmgr/max_freq
SETTLE_S=${SETTLE_S:-20}
SAMPLE_S=${SAMPLE_S:-45}
emc_orig=$(cat "$EMC")
gdm_orig=$(systemctl is-active gdm)
restore() {
    echo "$emc_orig" | sudo -n tee "$EMC" > /dev/null
    for c in $(seq 4 11); do echo 1 | sudo -n tee /sys/devices/system/cpu/cpu$c/online > /dev/null 2>&1; done
    [ "$gdm_orig" = active ] && [ "$(systemctl is-active gdm)" != active ] && sudo -n systemctl start gdm
}
trap restore EXIT
emc() { echo "$1" | sudo -n tee "$EMC" > /dev/null; }
headless() { sudo -n systemctl stop gdm; }
cores4() { for c in $(seq 4 11); do echo 0 | sudo -n tee /sys/devices/system/cpu/cpu$c/online > /dev/null; done; }
: > "$OUT/runs.txt"
for cfg in base emc665 emc204 headless cores4 combo base_end; do
    restore
    sleep 3
    case $cfg in
        emc665) emc 665600000 ;;
        emc204) emc 204000000 ;;
        headless) headless ;;
        cores4) cores4 ;;
        combo) emc 204000000; headless; cores4 ;;
    esac
    sleep "$SETTLE_S"
    echo "$(date -Is) $cfg emc_max=$(cat $EMC) emc_cur=$(cat /sys/class/devfreq/bwmgr/cur_freq) cpus=$(cat /sys/devices/system/cpu/online) gdm=$(systemctl is-active gdm)" | tee -a "$OUT/runs.txt"
    sudo -n tegrastats --interval 200 > "$OUT/tegra_$cfg.log" 2>&1 &
    tp=$!
    sleep "$SAMPLE_S"
    sudo -n kill "$tp" 2> /dev/null || kill "$tp" 2> /dev/null
    wait "$tp" 2> /dev/null
done
restore
echo "$(date -Is) done; restored emc_max=$(cat $EMC) cpus=$(cat /sys/devices/system/cpu/online) gdm=$(systemctl is-active gdm)" | tee -a "$OUT/runs.txt"

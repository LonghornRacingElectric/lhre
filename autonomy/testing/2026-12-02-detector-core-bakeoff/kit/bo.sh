#!/usr/bin/env bash
# Bake-off helper (run from Git Bash on the Windows machine).
#   bo.sh <lang> sync           copy your local work dir to the container's /work
#   bo.sh <lang> check          sync, then build + test through /kit/check.sh (logged)
#   bo.sh <lang> exec '<cmd>'   run a NON-build command in the container (ls, cat, apt-cache, cargo search...)
# <lang> is rust or cpp. Your local work dir is
#   C:/Users/Gray/lhr-planning/2026-12-02-bakeoff/<lang>/
# Edit files ONLY there (sync overwrites /work); never edit files inside the container.
set -u
lang=${1:?lang}; cmd=${2:?cmd}
LOCAL="/c/Users/Gray/lhr-planning/2026-12-02-bakeoff/$lang"
C="bakeoff-$lang"
sync_work() {
    tar -C "$LOCAL" --exclude=./target --exclude=./build -cf - . | ssh -o BatchMode=yes hil \
        "mkdir -p ~/bakeoff/$lang/work && tar -C ~/bakeoff/$lang/work -xf - && \
         for f in ~/bakeoff/$lang/work/*.sh; do [ -f \"\$f\" ] && sed -i 's/\r\$//' \"\$f\" && chmod +x \"\$f\"; done; true"
}
case $cmd in
    sync) sync_work ;;
    check) sync_work && ssh -o BatchMode=yes hil "docker exec -w /work $C bash /kit/check.sh" ;;
    exec) ssh -o BatchMode=yes hil "docker exec -w /work $C bash -lc $(printf %q "${3:?command}")" ;;
    *) echo "unknown command $cmd"; exit 2 ;;
esac

#!/bin/sh
# `lhre` on the Beam machine, called from Windows (beam/install.ps1 makes the command there).
# The Linux environment is off while people use the computer. This call starts it, and agentd needs some seconds.
set -eu
tries=150
while [ ! -S /run/lhre/agentd.sock ] && [ "$tries" -gt 0 ]; do
    tries=$((tries - 1))
    sleep 0.1
done
exec /usr/local/bin/lhre "$@"

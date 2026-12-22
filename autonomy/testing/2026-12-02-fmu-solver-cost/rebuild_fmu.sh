#!/usr/bin/env bash
# Rebuild OrionFMI's binary from the sources inside the FMU the way BobLib's
# exporter does (its CMake project, clang, install target), optionally with
# stats_patch.py's CVODE counters or other Release flags. Runs inside the
# simulation image (lhre-simulation, OpenModelica 1.27.1):
#   rebuild_fmu.sh IN.fmu OUT_DIR NAME [stats|plain] [CMAKE_C_FLAGS_RELEASE]
# Writes OUT_DIR/NAME/OrionFMI.fmu and OUT_DIR/NAME/build.log (every compile
# command, so the flags that were used are on record). Run it as root, like
# the export: the FMU's CMake project includes the Modelica library's C
# headers from /root/.openmodelica. OWNER=uid:gid hands the output back.
set -euo pipefail
IN=$1 OUT=$2 NAME=$3 PATCH=${4:-plain} FLAGS=${5:-}
HERE=$(cd "$(dirname "$0")" && pwd)
W=$(mktemp -d)
trap 'rm -rf "$W"' EXIT
mkdir -p "$OUT/$NAME"
python3 -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])' "$IN" "$W/fmu"
[ "$PATCH" = stats ] && python3 "$HERE/stats_patch.py" "$W/fmu/sources"
# The install target must put a fresh binary here, not leave the old one.
rm -f "$W/fmu/binaries/linux64/OrionFMI.so" "$W/fmu/binaries/linux-aarch64/OrionFMI.so"
cmake -S "$W/fmu/sources" -B "$W/build" -DCMAKE_C_COMPILER=clang \
    ${FLAGS:+"-DCMAKE_C_FLAGS_RELEASE=$FLAGS"} > "$OUT/$NAME/build.log" 2>&1
cmake --build "$W/build" --parallel "${JOBS:-16}" --target install -- VERBOSE=1 >> "$OUT/$NAME/build.log" 2>&1
ls "$W"/fmu/binaries/*/OrionFMI.so > /dev/null
python3 - "$W/fmu" "$OUT/$NAME/OrionFMI.fmu" <<'EOF'
import os, sys, zipfile
src, dst = sys.argv[1:]
with zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED) as z:
    for root, _, files in os.walk(src):
        for f in files:
            p = os.path.join(root, f)
            z.write(p, os.path.relpath(p, src))
EOF
[ -n "${OWNER:-}" ] && chown -R "$OWNER" "$OUT/$NAME"
echo "built $OUT/$NAME/OrionFMI.fmu ($PATCH${FLAGS:+, release flags: $FLAGS})"

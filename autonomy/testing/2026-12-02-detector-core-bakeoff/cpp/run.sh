#!/usr/bin/env bash
# ./run.sh DATASET_DIR PARAMS_TXT OUT_TXT
exec "$(dirname "$0")/build/detector" "$@"

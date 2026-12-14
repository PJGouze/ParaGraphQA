#!/bin/sh
set -eu
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
exec "${PARAGRAPHQA_PROFILE_PYTHON:-python3.12}" -E -s -B "$script_dir/profiler.py" "$@"

#!/bin/sh
set -eu
cd "$(dirname "$0")"
: "${DOT_ENV:?Set DOT_ENV to the absolute path of the key file}"
case "${1-}" in ''|*[!0-9]*) echo 'Supply a new numeric run ID' >&2; exit 2;; esac
test ! -e "paint-fast-$1"
export ROLLING_TRIAL=1 INPUT_CAUSALITY=1 FREEFALL_INPUT=1 INDEPENDENT_READER=0 CROSS_TURN_SHEETS=1 LIVE_GATEWAY=0 CLOCK_STEERING=0 QWEN_REASONING=0 PAINT_TOOL_SCALE=2.5 REPLAY_SEED=1063 MOVE_INTERVAL_MS=4 FULL_HISTORY=1 HISTORY_DEDUP=1
export STREAM_PATHS=1 VISUAL_CONTROL=1 PREDICTIONS=1 MIN_MOVE_MS=0
export PYTHONPATH="code:${PYTHONPATH:-}"
exec python house1206.py "$1"

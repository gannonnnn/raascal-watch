#!/bin/bash
# Open the talk cases, with the original GitHub timeline available as a separate case.
set -euo pipefail
RAASCAL_SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
export RAASCAL_LAUNCH_PATH="/incident-replay"
export RAASCAL_RUN_SCAN_ON_STARTUP="${RAASCAL_RUN_SCAN_ON_STARTUP:-false}"
exec bash "$RAASCAL_SCRIPT_DIR/start-raascal-watch.command"

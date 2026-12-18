#!/bin/bash
# Open the talk on its first slide, with the live dashboard available for the demo.
set -euo pipefail
RAASCAL_SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
export RAASCAL_LAUNCH_PATH="/presentation#slide=1"
# Rehearsal should not start a background API refresh unexpectedly. Run scan is
# still available from the dashboard, and an explicit environment override wins.
export RAASCAL_RUN_SCAN_ON_STARTUP="${RAASCAL_RUN_SCAN_ON_STARTUP:-false}"
exec bash "$RAASCAL_SCRIPT_DIR/start-raascal-watch.command"

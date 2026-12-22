#!/usr/bin/env bash
# Simulation backend only. start_diff_exec.sh remains the complete-system entry.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$ROOT/simulation/scripts/launch.py" --component sim "$@"

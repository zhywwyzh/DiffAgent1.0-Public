#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
source "$ROOT/simulation/scripts/environment.sh"
exec python3 "$ROOT/simulation/scripts/validate_components.py" "$@"

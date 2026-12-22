#!/usr/bin/env bash
# The calling entry has already validated the explicit --env unity selection.
unity_dispatch() {
    local component="$1"; shift
    local root
    root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
    exec python3 "$root/simulation/scripts/launch.py" --component "$component" "$@"
}

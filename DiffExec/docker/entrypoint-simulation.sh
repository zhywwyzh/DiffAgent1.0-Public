#!/usr/bin/env bash
set -euo pipefail
# A dev shell must be able to run build.sh on its first, empty volume.
# Component entry points always require an installed overlay.
if [[ "${SIMULATION_INSTALL:-auto}" == auto && ! -d /opt/diff-exec && ! -f /build/.diff-exec-build-complete ]]; then
    source /opt/ros/noetic/setup.bash
else
    source /workspace/simulation/scripts/environment.sh
fi
exec "$@"

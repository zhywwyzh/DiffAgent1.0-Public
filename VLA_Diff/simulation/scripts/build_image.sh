#!/usr/bin/env bash
# Run from any directory. An existing dependency tree is verified by build.sh.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
if [[ ! -f .simulation/deps/SHA256SUMS.json ]]; then
    python3 simulation/scripts/prepare_navigation.py
fi
cmp simulation/dependencies.json .simulation/deps/dependencies.json || {
    echo 'Dependency lock changed. Move .simulation/deps aside and retry.' >&2
    exit 1
}
tag=$(sed -n 's/^SIMULATION_IMAGE=//p' docker/.env.unity.example)
exec docker build --network=host --target developer \
    --build-arg "BUILD_JOBS=${BUILD_JOBS:-2}" \
    --build-arg "UBUNTU_MIRROR=${UBUNTU_MIRROR:-}" \
    -f docker/Dockerfile.simulation -t "${SIMULATION_IMAGE:-$tag}" "$@" .

#!/usr/bin/env bash
# Shared by docker exec, interactive shells and all simulation components.
source /opt/ros/noetic/setup.bash
INSTALL_MODE="${SIMULATION_INSTALL:-auto}"
if [[ "$INSTALL_MODE" == auto ]]; then
    # A partial local build must not silently switch back to the image.
    if [[ -f /build/.diff-exec-build-complete || -d /build/install || -d /build/build ]]; then
        INSTALL_MODE=local
    else
        INSTALL_MODE=prebuilt
    fi
fi
case "$INSTALL_MODE" in
    local)
        [[ -f /build/.diff-exec-build-complete ]] || { echo 'Local build incomplete. Complete build.sh first.' >&2; return 1; }
        export DIFF_EXEC_ACTIVE_INSTALL=/build/install
        ;;
    prebuilt) export DIFF_EXEC_ACTIVE_INSTALL=/opt/diff-exec ;;
    *) echo 'SIMULATION_INSTALL must be auto, prebuilt or local' >&2; return 1 ;;
esac
source "$DIFF_EXEC_ACTIVE_INSTALL/setup.bash"
export LD_LIBRARY_PATH="${DIFF_EXEC_ACTIVE_INSTALL}/lib:/opt/diff-exec/lib/runtime${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"

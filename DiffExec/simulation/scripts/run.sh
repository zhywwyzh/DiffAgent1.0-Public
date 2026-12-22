#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
source "$ROOT/simulation/scripts/environment.sh"
# docker exec skips ENTRYPOINT; environment.sh restores the same overlay here.
ACTION="${1:-help}"
if [[ $# -gt 0 ]]; then shift; fi
SCENE="${SCENE:-office}"
case "$SCENE" in
  office|neighborhood|timber_house|industrial_factory|logistics_warehouse|city_park|science_museum|scene63|scene55|scene58|scene14|scene39) ;;
  *) echo "Unknown SCENE: $SCENE" >&2; exit 1 ;;
esac
PROFILE=${SIM_PROFILE:-baseline}
[[ "$PROFILE" == baseline || "$PROFILE" == realistic || "$PROFILE" == randomized ]] || exit 2
health() {
    SIM_PROFILE="$PROFILE" python3 "$ROOT/simulation/ros/diff_exec_unity_bridge/scripts/sensor_health.py" "$@"
}
case "$ACTION" in
  sim)
    # Read numeric arguments as array elements; never eval configuration as shell.
    scene_args="$(python3 - "$ROOT/simulation/config/$SCENE.yaml" <<'PY'
import json, math, os, sys, yaml
c=yaml.safe_load(open(sys.argv[1]))
c['init_yaw']=math.radians(float(c['init_yaw_deg']))
if os.environ.get('CASE_JSON') or os.environ.get('CASE_FILE'):
    episode=json.loads(os.environ['CASE_JSON']) if os.environ.get('CASE_JSON') else json.load(open(os.environ['CASE_FILE']))
    if episode['scene'] != os.environ.get('SCENE','office'): raise SystemExit('CASE_FILE scene mismatch')
    for axis in 'xyz': c['init_'+axis]=episode['start']['position'][axis]
    c['init_yaw']=math.radians(float(episode['start']['yaw_deg']))
for k in ['init_x','init_y','init_z','map_size_x','map_size_y','ground_height','init_yaw']:
    v=float(c[k])
    if not math.isfinite(v): raise SystemExit('Nonfinite scene configuration')
    print(f'{k}:={v}')
PY
)"
    mapfile -t LAUNCH_ARGS <<< "$scene_args"
    [[ ${#LAUNCH_ARGS[@]} == 7 ]] || { echo 'Invalid scene configuration' >&2; exit 1; }
    LAUNCH_ARGS+=("auto_recover_fault:=${SIM_AUTO_RECOVER_FAULT:-false}")
    if [[ "$PROFILE" == baseline ]]; then
      exec roslaunch diff_exec_unity_bridge simulation.launch "${LAUNCH_ARGS[@]}" "scene:=$SCENE" "tcp_port:=${TCP_PORT:-10000}"
    else
      sensor_args="$(python3 "$ROOT/simulation/scripts/sim2real.py")"
      mapfile -t SENSOR_ARGS <<< "$sensor_args"
      LAUNCH_ARGS+=("${SENSOR_ARGS[@]}" "profile:=$PROFILE" "seed:=${SIM_SEED:-42}")
    fi
    exec roslaunch "$ROOT/simulation/ros/diff_exec_unity_bridge/launch/simulation.launch" "${LAUNCH_ARGS[@]}" "scene:=$SCENE" "tcp_port:=${TCP_PORT:-10000}"
    ;;
  check) health --timeout "${READY_TIMEOUT:-60}" ;;
  vln)
    case "${1-}" in
      --output-mode|--output_mode) OUTPUT_MODE="${2-}" ;;
      --output-mode=*|--output_mode=*) OUTPUT_MODE="${1#*=}" ;;
    esac
    output_args=()
    if [[ -v OUTPUT_MODE ]]; then
      [[ "$OUTPUT_MODE" == 2d || "$OUTPUT_MODE" == 3d ]] || { echo 'OUTPUT_MODE must be 2d or 3d' >&2; exit 2; }
      output_args+=("output_mode:=$OUTPUT_MODE")
    fi
    config="$ROOT/simulation/config/exec.yaml"
    if [[ "$PROFILE" != baseline ]]; then
      config="$(mktemp /tmp/diff-exec-fsm.XXXXXXXX.yaml)"
      trap 'rm -f "$config"' EXIT
      python3 "$ROOT/simulation/scripts/sim2real.py" --vln "$config"
    fi
    health --flight-ready --timeout "${READY_TIMEOUT:-60}"
    roslaunch diff_exec_unity_bridge exec.launch \
      "${output_args[@]}" \
      "config:=$config" \
      "adapter_config:=$ROOT/simulation/config/adapter.yaml" \
      "model_url:=${MODEL_URL:-http://127.0.0.1:2231/v1}"
    ;;
  terminal) exec rosrun diff_exec diff_exec_terminal "$@" ;;
  *) echo 'Usage: bash simulation/scripts/run.sh {sim|check|vln|terminal}'; [[ "$ACTION" == help ]] ;;
esac

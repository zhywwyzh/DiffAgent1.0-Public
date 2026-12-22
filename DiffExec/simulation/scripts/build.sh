#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BUILD_ROOT="${1:-/build}"
INSTALL_ROOT="${2:-$BUILD_ROOT/install}"
[[ -f /opt/ros/noetic/setup.bash ]] || { echo 'Build inside the simulation dev container (ROS Noetic required).' >&2; exit 1; }
if [[ ! -f "$ROOT/.simulation/deps/SHA256SUMS.json" && -d /opt/diff-exec-deps ]]; then
    mkdir -p "$ROOT/.simulation"
    [[ ! -e "$ROOT/.simulation/deps" ]] || { echo 'Incomplete .simulation/deps; review before replacing it.' >&2; exit 1; }
    echo 'Initializing .simulation/deps from the developer image.'
    cp -a /opt/diff-exec-deps "$ROOT/.simulation/deps"
fi
[[ -f "$ROOT/.simulation/deps/SHA256SUMS.json" ]] || { echo 'Run simulation/scripts/prepare_navigation.py first.' >&2; exit 1; }
source /opt/ros/noetic/setup.bash
python3 - "$ROOT/.simulation/deps" <<'PY'
import hashlib, json, sys
from pathlib import Path
r=Path(sys.argv[1])
for name, expected in json.loads((r/'SHA256SUMS.json').read_text()).items():
    if hashlib.sha256((r/name).read_bytes()).hexdigest() != expected:
        raise SystemExit('Prepared dependency modified: '+name)
PY
mkdir -p "$BUILD_ROOT/src"
python3 - "$ROOT" "$BUILD_ROOT/src" <<'PY'
import filecmp
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

def stage_plan_env(package, output):
    # Backoff consumes occupancy_inflate in every direction. Remove the camera
    # half-space filter only from this publisher in the build-local copy.
    grid = Path('src/grid_map.cpp')
    source = (package / grid).read_text()
    start = source.index('void GridMap::publishMapInflate()')
    end = source.index('\n}', start)
    publisher = source[start:end]
    heading = '  Eigen::Vector3d heading = (md_.camera_r_m_ * md_.cam2body_.block<3, 3>(0, 0).transpose()).block<3, 1>(0, 0);\n'
    culling = '''          Eigen::Vector3d relative_dir = (Eigen::Vector3d(xd, yd, zd) - md_.camera_pos_);
          if (heading.dot(relative_dir.normalized()) > 0.0)
'''
    if publisher.count(heading) != 1 or publisher.count(culling) != 1:
        raise SystemExit('Pinned planner occupancy_inflate publisher changed')
    publisher = publisher.replace(heading, '').replace(culling, '')
    updated = source[:start] + publisher + source[end:]
    shutil.copytree(package, output, dirs_exist_ok=True, ignore=shutil.ignore_patterns(grid.name))
    if not (output / grid).exists() or (output / grid).read_text() != updated:
        (output / grid).write_text(updated)

def stage_patched_package(package, output, patch_name, *trees):
    # Apply the pinned delta to a fresh copy. Preserve unchanged timestamps
    # across builds, including the CMake files and headers modified by patch.
    overlay = r / 'simulation/patches' / package.name
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        src = Path(tmp)
        shutil.copytree(package, src, dirs_exist_ok=True)
        subprocess.run(['patch', '-p1', '--batch', '--fuzz=0', '-i', str(overlay / patch_name)],
                       cwd=src, check=True)
        for tree in trees:
            shutil.copytree(overlay / tree, src / tree, dirs_exist_ok=True)
        for path in src.rglob('*'):
            if path.is_file():
                dest = output / path.relative_to(src)
                if not dest.exists() or not filecmp.cmp(path, dest, shallow=False):
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(path, dest)

r, target=map(Path,sys.argv[1:])
patches = {
    'diff_planner': ('planner.patch', 'src', 'include'),
    'traj_opt': ('lbfgs_iteration_count.patch',),
}
packages=[p for p in (r/'.simulation/deps').iterdir() if (p/'package.xml').is_file()]
packages += [r/'ros_ws/ros_utils/src'/p for p in ['quadrotor_msgs','diff_exec']]
packages += [r/'simulation/ros/diff_exec_unity_bridge']
for p in packages:
    dest=target/p.name
    if p.name == 'plan_env' or p.name in patches:
        overlay = target.parent / 'generated' / p.name
        if p.name == 'plan_env':
            stage_plan_env(p, overlay)
        else:
            stage_patched_package(p, overlay, *patches[p.name])
        if dest.is_symlink() and dest.resolve() == p.resolve():
            dest.unlink()  # Replace the original package link on incremental builds.
        p = overlay
    if dest.is_symlink():
        if dest.resolve() == p.resolve(): continue
        raise SystemExit(f'Build volume belongs to another checkout: {dest}; use a separate volume')
    if dest.exists(): raise SystemExit(f'Refusing to overwrite {dest}')
    dest.symlink_to(p.resolve(), target_is_directory=True)
PY
cd "$BUILD_ROOT"
rm -f .diff-exec-build-complete
catkin_make install -DCMAKE_BUILD_TYPE=Release -DCATKIN_ENABLE_TESTING=OFF \
    -DPYTHON_EXECUTABLE=/usr/bin/python3 \
    -DCMAKE_INSTALL_PREFIX="$INSTALL_ROOT" -j"${BUILD_JOBS:-2}" -l"${BUILD_JOBS:-2}"
printf '%s\n' "$ROOT" > .diff-exec-build-complete
echo "Built community C++ VLN FSM, adapter, terminal, planner, SO3 and bridge: $INSTALL_ROOT"

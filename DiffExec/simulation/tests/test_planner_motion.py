"""Exercise the build overlay and its ROS-independent motion math."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
DEPS = ROOT / ".simulation/deps"
OVERLAY = ROOT / "simulation/patches/diff_planner"


class PlannerMotionTests(unittest.TestCase):
    @unittest.skipUnless((DEPS / "diff_planner").is_dir(), "requires prepared navigation dependencies")
    def test_build_copy_only(self):
        script = (ROOT / "simulation/scripts/build.sh").read_text()
        stage = script.split('"$BUILD_ROOT/src" <<\'PY\'\n', 1)[1].split('\nPY\n', 1)[0]
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "src"
            source.mkdir()
            (source / "diff_planner").symlink_to(DEPS / "diff_planner")
            build = Path(tmp) / "generated/diff_planner"
            for _ in range(2):
                subprocess.run(["python3", "-c", stage, ROOT, source], check=True, capture_output=True)
                self.assertEqual((source / "diff_planner").resolve(), build)
                self.assertEqual((build / "src/traj_server.cpp").read_bytes(),
                                 (OVERLAY / "src/traj_server.cpp").read_bytes())
                fsm = (build / "src/diff_replan_fsm.cpp").read_text()
                self.assertIn("case SOFT_STOP:", fsm)
                self.assertIn('changeFSMExecState(WAIT_TARGET, "CURVE_BRAKE")', fsm)
                self.assertIn("publishExecution(touch_goal_, false)", fsm)
                self.assertNotIn('subscribe("/goal"', fsm)
                manager = (build / "src/planner_manager.cpp").read_text().split("::EmergencyStop(")[1].split("\n  }")[0]
                self.assertIn("traj_.setLocalTraj(curve_brake::stationary", manager)
                self.assertNotIn("setLocalTrajFromOpt", manager)
        for path, digest in json.loads((DEPS / "SHA256SUMS.json").read_text()).items():
            if path.startswith("diff_planner/"):
                self.assertEqual(hashlib.sha256((DEPS / path).read_bytes()).hexdigest(), digest, path)

    @unittest.skipUnless(shutil.which("g++") and (DEPS / "traj_opt").is_dir()
                         and Path("/usr/include/eigen3").is_dir(), "requires g++, Eigen and pinned traj_opt")
    def test_native_motion(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "motion"
            subprocess.run(["g++", "-std=c++14", "-I/usr/include/eigen3",
                            "-I", DEPS / "traj_opt/include", "-I", OVERLAY / "include",
                            "-I", ROOT / "ros_ws/ros_utils/src/diff_exec/include",
                            Path(__file__).with_suffix(".cpp"), "-o", binary], check=True)
            subprocess.run([binary], check=True)

    def test_execution_channel_and_limits(self):
        launch = ET.parse(ROOT / "simulation/ros/diff_exec_unity_bridge/launch/planner.launch")
        server = launch.find(".//node[@type='traj_server']")
        params = {p.get("name"): p.get("value") for p in server.findall("param")}
        self.assertEqual(params["traj_server/yaw_dot_max"], "1.04719755")
        self.assertEqual(params["traj_server/yaw_dot_dot_max"], "2.0943951")
        self.assertIsNotNone(server.find("remap[@to='/exec/planner/execution']"))
        executor = (OVERLAY / "src/traj_server.cpp").read_text()
        self.assertNotIn("/planning/yaw", executor)
        self.assertEqual(executor.count("yaw_.step("), 1)

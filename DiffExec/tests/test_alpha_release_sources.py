#!/usr/bin/env python3
"""Static checks for the native Alpha release and its generated configuration."""

import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
DIFF_EXEC_PACKAGE = ROOT / "ros_ws/ros_utils/src/diff_exec"
VLN_CONFIG = ROOT / "simulation/config/exec.yaml"
TEST_BIN = Path(os.environ.get(
    "VLN_ALPHA_TEST_BIN_DIR", ROOT / "ros_ws/ros_utils/devel/lib/diff_exec",
)).resolve()


def read_exec_fsm_sources():
    exec_fsm = DIFF_EXEC_PACKAGE / "src/exec_fsm"
    paths = {
        "node": DIFF_EXEC_PACKAGE / "src/nodes/exec_fsm_node.cpp",
        "header": DIFF_EXEC_PACKAGE / "include/diff_exec/exec_fsm/state_machine.hpp",
        "types": DIFF_EXEC_PACKAGE / "include/diff_exec/exec_fsm/types.hpp",
        "lifecycle": exec_fsm / "lifecycle.cpp",
        "setup": exec_fsm / "setup.cpp",
        "interaction": exec_fsm / "requests.cpp",
        "commands": exec_fsm / "command_planning.cpp",
        "search": exec_fsm / "target_search.cpp",
        "flight": exec_fsm / "flight_operations.cpp",
        "execution": exec_fsm / "motion_execution.cpp",
        "monitor": exec_fsm / "monitor.cpp",
    }
    return {name: path.read_text(encoding="utf-8") for name, path in paths.items()}


def fsm_function(source, name):
    start = source.index(f" DiffExecFsm::{name}(")
    return source[start:source.index("\n}", start)]


class AlphaReleaseSourceTests(unittest.TestCase):
    def test_navigation_height_defaults_and_config(self):
        safety = yaml.safe_load(VLN_CONFIG.read_text(encoding="utf-8"))["policy"]["safety"]
        self.assertIs(safety["min_height_enabled"], False)
        self.assertIs(safety["max_height_enabled"], False)
        self.assertEqual(safety["min_height"], 0.8)
        self.assertEqual(safety["max_height"], 2.0)

        sources = read_exec_fsm_sources()
        setup = sources["setup"]
        for key, field in (("min_height", "minimum_height"), ("max_height", "maximum_height")):
            self.assertIn(f"bool {field}_enabled = false;", sources["types"])
            self.assertIn(f'safety("{key}_enabled", config.{field}_enabled)', setup)
            self.assertIn(f'safety("{key}", config.{field})', setup)
            self.assertRegex(setup, rf"if \(config\.{field}_enabled &&\s+\([^;]*!std::isfinite\(config\.{field}\)")
        self.assertRegex(setup, r"config\.minimum_height_enabled && config\.maximum_height_enabled &&\s+"
                                r"config\.minimum_height >= config\.maximum_height")

    def test_navigation_uses_unmodified_height_before_commit(self):
        sources = read_exec_fsm_sources()
        search = sources["search"]
        gate = fsm_function(search, "navigationHeightAllowed")
        finite = gate.index("if (!std::isfinite(height))")
        self.assertLess(finite, gate.index("config_.minimum_height_enabled && height < config_.minimum_height"))
        self.assertLess(finite, gate.index("config_.maximum_height_enabled && height >= config_.maximum_height"))
        self.assertIn("failCurrentTask(generation, rejection, true)", gate)

        dispatch = fsm_function(search, "dispatchConfirmedTarget")
        translation = fsm_function(sources["commands"], "planTranslation")
        publish = fsm_function(sources["execution"], "publishAction")
        self.assertLess(dispatch.index("navigationHeightAllowed(plan.target_pose[2], generation)"),
                        dispatch.index("const bool already_reached"))
        self.assertLess(translation.index("navigationHeightAllowed(result->waypoint[2], generation)"),
                        translation.index("config_.stable_height = result->stable_height"))
        self.assertLess(publish.index("navigationHeightAllowed(target[2], expected_generation)"),
                        publish.index("message.target_pose.position.z = target[2]"))
        backoff = fsm_function(search, "backoffWaypoint")
        for field in ("minimum_height", "maximum_height"):
            self.assertIn(f"config_.{field}_enabled ? std::optional{{config_.{field}}} : std::nullopt", backoff)
            for body in (dispatch, translation, publish, fsm_function(search, "execSearch")):
                self.assertNotIn(f"config_.{field}", body)

    def test_quadrotor_message_cleanup_keeps_navigation_contracts(self):
        package = ROOT / "ros_ws/ros_utils/src/quadrotor_msgs"
        cmake = (package / "CMakeLists.txt").read_text(encoding="utf-8")
        for name in ("TrackCommand", "Instruction-old", "Instruction-new"):
            self.assertFalse((package / "msg" / f"{name}.msg").exists())
            self.assertNotIn(f"{name}.msg", cmake)
        for name in ("Instruction", "EgoGoalSet", "PositionCommand", "TakeoffLand"):
            self.assertTrue((package / "msg" / f"{name}.msg").is_file())
            self.assertIn(f"{name}.msg", cmake)

        for name in ("Instruction", "EgoGoalSet"):
            self.assertNotIn(b"SOURCE_TASK_", (package / "msg" / f"{name}.msg").read_bytes())

        instruction = (package / "msg/Instruction.msg").read_text(encoding="utf-8")
        self.assertEqual(
            [line for line in instruction.splitlines() if line.startswith("uint8 TURN_")],
            ["uint8 TURN_GOAL = 5", "uint8 TURN_WAYPOINT_NAV = 7",
             "uint8 TURN_SAVE_SCENE_GRAPH = 9", "uint8 TURN_LOAD_SCENE_GRAPH = 10"],
        )
        for field in ("goal", "yaw", "nav_waypoint", "nav_yaw", "map_folder"):
            self.assertRegex(instruction, rf"(?m)^\S+ {field}$")
        ego_goal = (package / "msg/EgoGoalSet.msg").read_text(encoding="utf-8")
        for field in ("goal", "yaw", "look_forward", "goal_to_follower", "yaw_mode", "yaw_path_mode"):
            self.assertRegex(ego_goal, rf"(?m)^\S+\s+{field}$")

    def test_navigation_runtime_contracts(self):
        sources = read_exec_fsm_sources()
        exec_fsm = "\n".join(sources.values())
        node = sources["node"]
        lifecycle = sources["lifecycle"]
        setup = sources["setup"]
        flight = sources["flight"]
        search = sources["search"]
        self.assertIn("class DiffExecFsm", sources["header"])
        self.assertIn("plan_search_action(", search)
        self.assertIn("Waiting for sensor readiness...", setup)
        self.assertIn("Initialization complete", setup)
        self.assertIn("Diff-Exec started successfully", setup)
        self.assertIn("model_warmup_enabled", setup)
        self.assertIn("model_warmup_timeout", setup)
        self.assertIn("vlm_.warmup(", setup)
        self.assertIn("vision model warmup completed", setup)
        self.assertIn("startup will continue", setup)
        self.assertLess(
            setup.index("vlm_.warmup("),
            setup.index("Diff-Exec started successfully"),
        )
        self.assertIn('std::setlocale(LC_CTYPE, "")', node)
        self.assertIn("std::setvbuf(stdout, nullptr, _IONBF, 0)", node)
        self.assertIn("New ExecRequest received:", sources["interaction"])
        self.assertIn("takeoff_state_checks_enabled", sources["types"])
        self.assertIn("takeoff state checks are disabled", setup)
        self.assertIn(
            "if (!config_.takeoff_state_checks_enabled) return {};",
            flight,
        )
        self.assertIn("if (config_.takeoff_state_checks_enabled)", flight)
        takeoff_wait_quiet = fsm_function(flight, "execTakeoffWaitQuiet")
        self.assertIn("s.px4_state_fresh && s.px4_state != kPx4ManualCtrl", takeoff_wait_quiet)
        self.assertIn("takeoffStateConflictMessage(", flight)
        self.assertIn("/px4ctrl/state=", flight)
        self.assertIn("上一轮起飞仍在进行或尚未复位", flight)
        self.assertIn("当前正在自动降落", flight)
        self.assertIn("按当前配置仍将下发", flight)
        self.assertIn("mavrosStatusSuffix(", flight)
        self.assertNotIn(
            "当前飞机不在地面手动控制状态，不能重复执行 takeoff",
            exec_fsm,
        )
        self.assertIn(
            "[起飞已取消] takeoff 请求尚未下发，当前仅执行软制动",
            lifecycle,
        )
        self.assertIn("stopped_operation == FlightOperation::None && queued_takeoff", lifecycle)
        self.assertIn("[起飞任务已中止]", lifecycle)
        emergency_stop = lifecycle[
            lifecycle.index("void DiffExecFsm::enterEmergencyStop("):
            lifecycle.index("void DiffExecFsm::resetCommandRuntimeLocked()")
        ]
        self.assertIn("FlightOperation::TakeoffWaitSoftStop", emergency_stop)
        self.assertIn("FlightOperation::TakeoffWaitQuiet", emergency_stop)
        self.assertIn("FlightOperation::TakeoffWaitAccepted", emergency_stop)
        self.assertIn("FlightOperation::TakeoffWaitHover", emergency_stop)
        self.assertIn("px4_state_ == kPx4AutoHover", emergency_stop)
        dispatch = fsm_function(flight, "advanceFlightOperation")
        for phase in ("TakeoffWaitQuiet", "TakeoffWaitAccepted", "LandWaitHover", "LandWaitAccepted"):
            self.assertRegex(dispatch, rf"case FlightOperation::{phase}:\s+return exec{phase}\(s\);")
        self.assertIn("!s.px4_state_fresh", takeoff_wait_quiet)
        self.assertLess(
            takeoff_wait_quiet.index("按当前配置仍将下发"),
            takeoff_wait_quiet.index("publishTakeoffLand(true, s.generation)"),
        )
        self.assertIn(
            "[拒绝] 飞机尚未解锁，takeoff 指令未发送；"
            "请先打开遥控器并完成手动解锁",
            flight,
        )
        self.assertIn("[起飞失败] 飞机尚未解锁，起飞命令未发送", flight)
        self.assertIn('"/mavros/extended_state"', setup)
        self.assertIn("mavrosExtendedStateCallback", flight)
        self.assertIn("LANDED_STATE_ON_GROUND", flight)
        self.assertIn("s.landed_on_ground && !s.armed", dispatch)
        self.assertIn('"[已完成] 飞机已落地"', flight)
        landing_hover = fsm_function(flight, "execLandWaitHover")
        self.assertIn("!s.mavros_state_fresh || !s.px4_state_fresh", landing_hover)
        self.assertIn('mavros_mode != "OFFBOARD"', landing_hover)
        self.assertNotIn("control_fresh", landing_hover)
        self.assertNotIn("rc_flight_mode_ready", landing_hover)
        self.assertNotIn("rcFlightModeReadyLocked", exec_fsm)
        self.assertNotIn("自动降落已完成，控制权已回到遥控器", exec_fsm)
        self.assertNotIn("ESCStatus", exec_fsm)
        self.assertIn('"monitor/navigation_progress"', setup)
        self.assertIn('"monitor/exec_debug"', setup)
        self.assertIn("publishPointCloudDebug(*plan)", search)
        for field in (
            "patch_count=",
            "valid_count=",
            "overdepth_ratio=",
            "ray_hit_count=",
            "selected_count=",
            "fallback=",
        ):
            self.assertIn(field, sources["monitor"])
        self.assertIn("publishNavigationProgress", sources["monitor"])
        self.assertIn("[搜索] 当前视角未找到", search)
        self.assertIn("[搜索] 第一圈未找到", search)
        self.assertIn("[搜索结束] 上升后再次环视仍未找到", search)
        self.assertIn("[目标] 已找到", search)
        self.assertIn("filter_near_points(", search)
        self.assertIn("safety backoff before VLN", search)
        self.assertIn("requesting VLN for target", search)
        self.assertIn("VLN request failed", search)
        self.assertIn('"[diff-exec-fsm] visible=%s"', search)
        self.assertNotIn("VLM response:", exec_fsm)
        self.assertNotIn("bbox=%s", exec_fsm)
        self.assertIn("observation.request_ok", search)
        self.assertRegex(fsm_function(search, "execSearch"),
                         r"if \(phase == FsmState::GroundSearch\) \{\s+return execGroundSearch\(")
        ground_branch = fsm_function(search, "execGroundSearch")
        locate = fsm_function(search, "locate")
        self.assertIn("vlm_.search_and_locate(", locate)
        self.assertIn("frame.rgb_image, command.object_name, config_.grounding_mode)", locate)
        for branch in (ground_branch, fsm_function(search, "execSearch")):
            self.assertIn("locate(command, frame)", branch)
            self.assertIn("failCurrentTask(generation, kIndexedFailure", branch)
            self.assertLess(branch.index("locate(command, frame)"),
                            branch.index("generation != task_generation_ || commands_.empty()"))
            self.assertLess(branch.index("generation != task_generation_ || commands_.empty()"),
                            branch.index("publishIndexedImage(observation.marked)"))
        self.assertIn("publishNavigationImage(", ground_branch)
        self.assertNotIn("detectionPlan(", ground_branch)
        self.assertNotIn("indexedPlan(", ground_branch)
        self.assertNotIn("publishAction(", ground_branch)
        self.assertIn("plan_not_before_", lifecycle)
        self.assertIn("resetTaskRuntimeLocked()", lifecycle)
        self.assertIn("spatialDistance(plan.target_pose", search)
        self.assertIn("no clear backoff sector; skip forced backoff", search)
        self.assertIn("first_mission_image_.release()", sources["execution"])
        self.assertIn("command_type_ = kCommandTypeWait", sources["header"])
        self.assertIn("message.object_pose.orientation.w = 1.0", sources["execution"])
        self.assertNotIn("command_type_ = kCommandTypeGo", exec_fsm)
        self.assertNotIn("multi_image_thinking", exec_fsm)
        self.assertNotIn("2233", exec_fsm)

        terminal = (ROOT / (
            "ros_ws/ros_utils/src/diff_exec/"
            "src/nodes/operator_terminal_node.cpp"
        )).read_text(encoding="utf-8")
        self.assertIn('"/monitor/navigation_progress"', terminal)
        self.assertIn("navigationProgressCallback", terminal)
        self.assertIn('"/monitor/exec_debug"', terminal)
        self.assertIn("pointCloudDebugCallback", terminal)
        self.assertIn("debug_enabled_ && updates_enabled_", terminal)
        self.assertIn('std::string(argv[index]) == "--debug"', terminal)
        self.assertIn("仅增加日志，不改变飞行动作", terminal)
        self.assertIn("Semantic interpretation and telemetry admission belong to the VLN FSM", terminal)
        self.assertIn("isPriorityLandingRequest", terminal)
        self.assertIn('"/monitor/if_plan"', terminal)
        self.assertIn("planning_in_progress_", terminal)
        self.assertIn("control && control->kind == diff_exec::CommandKind::Landing", terminal)
        self.assertIn("terminal.isBusy() && !priority_landing", terminal)
        self.assertIn("当前任务仍在执行；如需停止，请先输入 /stop", terminal)
        self.assertIn("return std::nullopt;", terminal)
        self.assertNotIn(
            "[拒绝] 飞机尚未解锁，takeoff 指令未发送；"
            "请先打开遥控器并完成手动解锁",
            terminal,
        )

        sensor_fusion = (ROOT / (
            "ros_ws/ros_utils/src/diff_exec/"
            "src/sensors/sensor_fusion.cpp"
        )).read_text(encoding="utf-8")
        self.assertIn(
            "std::vector<diff_exec::Vec3> inflatedObstacleSnapshot()",
            sensor_fusion,
        )
        self.assertIn("inflated_obstacles_ = points", sensor_fusion)
        self.assertIn("tryBuildFrameLocked(false)", sensor_fusion)
        self.assertIn("std::deque<RgbSample> rgb_frames_", sensor_fusion)
        self.assertIn("while (rgb_frames_.size() > 50)", sensor_fusion)
        self.assertIn("std::min_element(", sensor_fusion)
        self.assertIn("last_built_cloud_stamp_", sensor_fusion)
        self.assertNotIn("latest_rgb_image_", sensor_fusion)
        self.assertIn("finite_index++", sensor_fusion)
        self.assertIn('"robot/current_state"', sensor_fusion)
        self.assertIn("conversion.percent_point = 0.3", sensor_fusion)

        vlm_client = (DIFF_EXEC_PACKAGE / "src/inference/vlm_client.cpp").read_text(
            encoding="utf-8"
        )
        self.assertIn("VlmClient::search_and_locate(", vlm_client)
        self.assertIn("VlmClient::warmup(", vlm_client)
        self.assertIn("total_timeout_seconds", vlm_client)
        self.assertIn("CURLOPT_TIMEOUT_MS, 0L", vlm_client)
        self.assertIn("image.original_width : image.original_height", vlm_client)
        self.assertIn("result[index] * kImageCanvas / 1000.0", vlm_client)
        self.assertIn("std::clamp(canvas_pixel, 0.0, content) * original / content", vlm_client)

    def test_indexed_search_uses_common_handover_and_above_clearance(self):
        sources = read_exec_fsm_sources()
        search = sources["search"]
        locate = fsm_function(search, "locate")
        self.assertIn('config_.output_mode == "2d"', locate)
        self.assertEqual(locate.count("vlm_.search_and_locate("), 1)
        self.assertIn("base_policy_.prepareIndexedWaypoint(frame, command, offset)", locate)
        self.assertIn("vlm_.invoke_indexed(request.image, request.prompt, request.grammar)", locate)
        self.assertIn("result.point = parse_indexed_waypoint(", locate)
        self.assertLess(locate.index("result.visible = result.point.has_value()"), locate.index("result.request_ok = true"))
        self.assertNotIn("frame.stamp", locate)
        flight = fsm_function(search, "execSearch")
        self.assertLess(flight.index("kIndexedFailure"), flight.index("plan_search_action("))
        self.assertLess(flight.index("base_policy_.indexedPlan("), flight.index("if (!plan->depth_match_ok)"))
        self.assertLess(flight.index("if (!plan->depth_match_ok)"), flight.index("pending_detection_ = *plan"))
        self.assertLess(flight.index("FsmState::Handover"), flight.index("requestStopLocked()"))
        self.assertLess(flight.index("if (plan->depth_match_ok)"), flight.index("config_.overdepth_loop_distance"))
        self.assertLess(flight.index("config_.overdepth_loop_distance"),
                        flight.index("publishAction(target, true, plan->object_pose, CompletionMode::ReacquireSearch"))
        self.assertIn('plan->top.reason = "indexed_top_mismatch"', flight)
        top = fsm_function(search, "observeTop")
        rewrite = top.split('if (config_.output_mode == "2d") {', 1)[1].split('}', 1)[0]
        for axis in range(3):
            self.assertIn(f'plan.target_pose[{axis}] =', rewrite)
        self.assertIn('plan.top.position[2] = top_peak_', top)
        self.assertIn('plan.target_pose[2] + 1e-9 < *minimum_above_z',
                      fsm_function(search, "dispatchConfirmedTarget"))

    @unittest.skipUnless((TEST_BIN / "diff_exec_fsm").is_file(), "requires community FSM binary")
    def test_fsm_output_mode_controls_unity_depth_subscription(self):
        from rosmaster.master import Master
        from xmlrpc.client import ServerProxy

        config = yaml.safe_load((ROOT / "simulation/config/exec.yaml").read_text())
        self.assertEqual(config["ros"]["topics"]["depth_topic"], "/simulation/depth")
        self.assertEqual(config["policy"]["vlm"]["output_mode"], "2d")
        master = Master(port=0)
        master.start()
        self.addCleanup(master.stop)
        with tempfile.TemporaryDirectory() as directory, ServerProxy(master.uri) as server:
            path = Path(directory) / "fsm.yaml"
            for variant, mode, override, expected in (
                ("unity", None, None, "2d"), ("unity", "2d", "3d", "3d"),
                ("unity", "3d", None, "3d"), ("unity", "3d", "2d", "2d"),
                ("real", "3d", None, "3d"), ("unity", "invalid", None, None),
                ("unity", "2d", "bad", None), ("unity", "2d", "42", None),
            ):
                with self.subTest(variant=variant, mode=mode, override=override):
                    config["variant"] = variant
                    config["ros"]["topics"]["depth_topic"] = "/test/custom_depth"
                    vlm = config["policy"]["vlm"]
                    if mode is None:
                        vlm.pop("output_mode")
                    else:
                        vlm["output_mode"] = mode
                    path.write_text(yaml.safe_dump(config))
                    cmd = [TEST_BIN / "diff_exec_fsm", "_config_path:="+str(path)]
                    if override is not None:
                        cmd.append("_output_mode:="+override)
                    env = dict(os.environ, ROS_MASTER_URI=master.uri, ROS_IP="127.0.0.1")
                    with subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE,
                                          stderr=subprocess.STDOUT, text=True) as node:
                        try:
                            lines = []
                            for line in node.stdout:
                                lines.append(line)
                                if "Waiting for sensor readiness..." in line:
                                    break
                            log = "".join(lines)
                            if expected is None:
                                self.assertIn("output_mode must be 2d or 3d", log)
                                self.assertEqual(node.wait(), 2)
                                continue
                            self.assertIn("output_mode="+expected, log)
                            publishers, subscribers, _ = server.getSystemState("/mode_test")[2]
                            dense = variant == "unity" and expected == "3d"
                            self.assertEqual("/test/custom_depth" in dict(subscribers), dense)
                            self.assertEqual("/simulation/request_depth" in dict(publishers), dense)
                        finally:
                            if node.poll() is None:
                                node.send_signal(signal.SIGINT)

    def test_native_operator_commands_object_names_and_backward_motion(self):
        subprocess.run([str(TEST_BIN / "test_alpha_native_commands")], check=True)

    def test_alpha_cloud_input(self):
        from rosmaster.master import Master

        master = Master(port=0)
        master.start()
        try:
            env = {**os.environ, "ROS_MASTER_URI": master.uri}
            subprocess.run([str(TEST_BIN / "test_alpha_cloud_input")], env=env, check=True)
        finally:
            master.stop()

    def test_alpha_planner_adapter_is_native_roscpp(self):
        source = ROOT / (
            "ros_ws/ros_utils/src/diff_exec/"
            "src/nodes/planner_adapter_node.cpp"
        )
        cmake = ROOT / "ros_ws/ros_utils/src/diff_exec/CMakeLists.txt"
        launch = ROOT / "simulation/ros/diff_exec_unity_bridge/launch/exec.launch"
        self.assertTrue(source.is_file())
        source_text = source.read_text(encoding="utf-8")
        for token in (
            "class DiffPlannerAdapter",
            "void commandCallback(",
            "void trajectoryCallback(",
            "void monitorCompletion(",
        ):
            self.assertIn(token, source_text)
        cmake_text = cmake.read_text(encoding="utf-8")
        self.assertIn("add_executable(diff_exec_planner_adapter", cmake_text)
        self.assertIn("add_library(exec_alpha_operator_commands STATIC", cmake_text)
        self.assertIn("add_library(exec_alpha_core STATIC", cmake_text)
        launch_text = launch.read_text(encoding="utf-8")
        self.assertIn('type="diff_exec_planner_adapter"', launch_text)

    def test_alpha_control_handoff_accepts_cmd_ctrl_and_binds_yaw_to_execution(self):
        source_dir = ROOT / (
            "ros_ws/ros_utils/src/diff_exec/src/nodes"
        )
        sources = read_exec_fsm_sources()
        flight = sources["flight"]
        terminal = (source_dir / "operator_terminal_node.cpp").read_text(
            encoding="utf-8"
        )
        for source, signature, end in (
            (flight, "void DiffExecFsm::refreshControlReadyLocked(", "\n}"),
            (terminal, "void refreshControlReadyLocked(", "\n  }"),
        ):
            self.assertIn("state == kPx4AutoHover || state == kPx4CommandCtrl", source)
            self.assertIn("px4AllowsAutonomousCommand(px4_state_)", source)
            self.assertIn("autonomousControlValuesReadyLocked()", source)
            start = source.index(signature)
            refresh = source[start:source.index(end, start)]
            self.assertIn("autonomousControlValuesReadyLocked()", refresh)
            self.assertNotIn("autonomousReadyRawLocked(now)", refresh)
        self.assertIn("/mavros/state 状态缺失或已超时", flight)
        self.assertIn("/mavros/state.connected=false", flight)
        self.assertIn(
            "/px4ctrl/state 状态缺失或已超时，自主指令未发送",
            flight,
        )
        self.assertIn(
            "/mavros/rc/in 状态缺失或已超时，自主指令未发送",
            flight,
        )
        self.assertIn("/mavros/state.mode=", flight)
        self.assertIn(
            "当前仅允许 AUTO_HOVER(2) 或 CMD_CTRL(3)",
            flight,
        )
        self.assertIn(
            "遥控器未处于机载控制/跟随轨迹档位",
            flight,
        )
        self.assertIn("遥控器摇杆未回中", flight)
        self.assertIn("控制状态尚未连续稳定", flight)
        self.assertNotIn(
            "当前尚未稳定进入机载悬停/跟随轨迹状态，"
            "或遥控器摇杆未回中",
            "\n".join(sources.values()),
        )
        self.assertIn(
            "软制动后持续未进入 AUTO_HOVER(2)",
            flight,
        )
        self.assertIn("double control_state_timeout = 2.0;", sources["types"])

        config = VLN_CONFIG.read_text(encoding="utf-8")
        self.assertIn("state_timeout: 2.0", config)
        self.assertIn("ready_hold: 0.5", config)

        adapter = (source_dir / "planner_adapter_node.cpp").read_text(
            encoding="utf-8"
        )
        monitor = adapter[
            adapter.index("void monitorCompletion("):adapter.index("ros::NodeHandle node_")
        ]
        self.assertNotIn("publishYaw(", adapter)
        self.assertNotIn("publishGoal(", adapter)
        self.assertNotIn("/planning/yaw", adapter)
        self.assertIn("execution->action_id != active_motion_command_->action_id", adapter)
        self.assertIn("execution->motion_kind != active_motion_command_->kind", adapter)
        self.assertIn("diff_exec::yawSatisfied(", monitor)
        self.assertLess(monitor.index("if (!stable)"), monitor.index("MotionStatus::SUCCEEDED"))
        self.assertLess(monitor.index("MotionStatus::SUCCEEDED"), monitor.index("publishStopping(false)"))

    def test_action_yaw_policy_and_execution_contract(self):
        source = read_exec_fsm_sources()["execution"]
        self.assertIn("command.yaw_policy = MotionCommand::HOLD", fsm_function(source, "requestStopLocked"))
        publish = " ".join(fsm_function(source, "execPublishLocked").split())
        self.assertIn("command.kind = yaw_only ? MotionCommand::ROTATE : MotionCommand::NAVIGATE;", publish)
        self.assertIn("if (yaw_only) command.yaw_policy = MotionCommand::ALIGN_AT_END;", publish)
        self.assertIn("else if (action_->completion == CompletionMode::ReacquireSearch || "
                      "action_->completion == CompletionMode::TargetTravel || "
                      "action_->completion == CompletionMode::ReturnTravel) "
                      "command.yaw_policy = MotionCommand::APPROACH;", publish)
        self.assertIn("action_->completion == CompletionMode::ReacquireSearch "
                      "? FsmState::Approach : FsmState::WaitAction;", publish)
        self.assertIn("else command.yaw_policy = MotionCommand::HOLD;", publish)
        self.assertIn("result_publisher_.publish(message)", publish)
        fields = (DIFF_EXEC_PACKAGE / "msg/PlannerExecution.msg").read_text().splitlines()
        for field in ("uint64 action_id", "uint8 motion_kind", "uint8 yaw_policy",
                      "float64 yaw_reference", "bool stationary_hold", "traj_utils/PolyTraj trajectory"):
            self.assertIn(field, fields)

    def test_confirmed_targets_share_travel_and_only_basic_aligns(self):
        sources = read_exec_fsm_sources()
        dispatch = " ".join(fsm_function(sources["search"], "dispatchConfirmedTarget").split())
        self.assertIn('const bool post_align = command.mission_type == 1 && !command.object_name.empty() && '
                      '(command.nav_mode.empty() || command.nav_mode == "basic") && command.side.empty();', dispatch)
        self.assertIn("publishAction(plan.target_pose, true, plan.object_pose, CompletionMode::TargetTravel, "
                      "generation, post_align, std::nullopt, false, minimum_above_z)", dispatch)
        self.assertNotIn("CompletionMode::ReacquireSearch", dispatch)
        publish = fsm_function(sources["execution"], "publishAction")
        self.assertIn("align_to_object ? object : std::nullopt", publish)
        self.assertIn("result->waypoint, false, {}, CompletionMode::CompleteCommand",
                      fsm_function(sources["commands"], "planTranslation"))
        self.assertIn("*backoff, false, {}, CompletionMode::ReplanCommand",
                      fsm_function(sources["search"], "execSearch"))

    def test_return_reuses_one_history_record_across_stages(self):
        sources = read_exec_fsm_sources()
        plan = " ".join(fsm_function(sources["commands"], "planReturn").split())
        travel = fsm_function(sources["commands"], "publishReturnTravel")
        complete = " ".join(fsm_function(sources["execution"], "execCompleteAction").split())
        self.assertIn('command.return_target == "origin"', plan)
        self.assertIn('command.return_target == "previous"', plan)
        self.assertEqual(plan.count("history_.takePrevious()"), 1)
        self.assertEqual(plan.count("history_.latestObject(spec)"), 1)
        self.assertEqual(plan.count("recordPreparedCommand("), 1)
        self.assertLess(plan.index("recordPreparedCommand("), plan.index("CompletionMode::BeginReturnTravel"))
        self.assertIn("publishAction(turn, false, align_target, CompletionMode::BeginReturnTravel, "
                      "generation, align_target.has_value(), std::nullopt, true, std::nullopt, *target)", plan)
        self.assertIn("publishReturnTravel(*target, align_target, *current, generation)", plan)
        self.assertNotIn("CompletionMode::TargetTravel", plan)
        publish = fsm_function(sources["execution"], "publishAction")
        self.assertIn("action.return_target = return_target;", publish)
        self.assertIn("action.align_target = align_target;", publish)
        self.assertIn("action.record_id = history_.currentId();", publish)
        self.assertIn("case CompletionMode::BeginReturnTravel: "
                      "publishReturnTravel(completed.return_target.value(), completed.align_target, "
                      "*reached, completed.task_generation); return true;", complete)
        for token in ("takePrevious(", "latestObject(", "recordPreparedCommand(", "planReturn(", "ReacquireSearch"):
            self.assertNotIn(token, travel)
        self.assertIn("case CompletionMode::ReturnTravel: case CompletionMode::TargetTravel:", complete)

    def test_object_return_missing_history_fails_before_origin_fallback(self):
        plan = " ".join(fsm_function(read_exec_fsm_sources()["commands"], "planReturn").split())
        missing = ('if (!target && command.return_target == "object") { '
                   'failCurrentTask(generation, "[返回失败] 没有找到该物体的已完成位置记录：" '
                   '+ command.object_name); return; }')
        self.assertLess(plan.index("history_.latestObject(spec)"), plan.index(missing))
        for later in ("缺少新鲜里程计", "using default origin", "recordPreparedCommand(", "publishAction("):
            self.assertLess(plan.index(missing), plan.index(later))

    def test_object_return_aligns_from_actual_pose_near_and_after_travel(self):
        sources = read_exec_fsm_sources()
        plan = fsm_function(sources["commands"], "planReturn")
        travel = fsm_function(sources["commands"], "publishReturnTravel")
        complete = fsm_function(sources["execution"], "execCompleteAction")
        align = fsm_function(sources["execution"], "alignmentWaypoint")
        self.assertIn("target = match->pose;", plan)
        self.assertIn("align_target = match->object_pose;", plan)
        self.assertIn("recordPreparedCommand(std::move(spec), *target, align_target, generation)", plan)
        self.assertIn("const auto& pose = current.pose;", travel)
        self.assertIn("alignmentWaypoint(pose, align_target, arrival_yaw)", travel)
        self.assertIn("const auto reached = base_policy_.latestOdometry();", complete)
        self.assertRegex(complete, r"alignmentWaypoint\(\s*reached->pose, completed\.align_target, "
                                   r"completed\.explicit_align_yaw\)")
        self.assertIn("if (align_target) desired_yaw = bearing_to_object(pose, *align_target);", align)
        self.assertIn("post_align_waypoint(pose, *desired_yaw, kPostAlignYawTolerance)", align)
        self.assertIn("align_target ? std::nullopt : std::optional{target[5]}", travel)

    def test_return_distance_and_yaw_boundaries(self):
        sources = read_exec_fsm_sources()
        plan = fsm_function(sources["commands"], "planReturn")
        travel = " ".join(fsm_function(sources["commands"], "publishReturnTravel").split())
        self.assertIn("search_success_distance = 0.3;", sources["types"])
        self.assertIn("kPostAlignYawTolerance = 5.0 * M_PI / 180.0;", sources["types"])
        # Vertical moves and exactly 90 degrees must not trigger a pre-turn.
        horizontal = plan.index("if (std::hypot(dx, dy) > config_.search_success_distance)")
        behind = plan.index("if (std::abs(diff_exec::angular_diff(bearing, pose[5])) > M_PI / 2.0)")
        self.assertLess(horizontal, behind)
        self.assertLess(behind, plan.index("CompletionMode::BeginReturnTravel"))
        self.assertIn("if (std::hypot(dx, dy, target[2] - pose[2]) <= config_.search_success_distance)", travel)
        near, far = travel.split("target[5] = (dx != 0 || dy != 0) ? std::atan2(dy, dx) : pose[5];")
        self.assertIn("alignmentWaypoint(pose, align_target, arrival_yaw)", near)
        self.assertIn("if (!align) return finishCurrentCommand(generation, {}, current);", near)
        self.assertIn("CompletionMode::CompleteCommand, generation, false, std::nullopt, true", near)
        self.assertIn("publishAction(target, false, align_target, CompletionMode::ReturnTravel, "
                      "generation, align_target.has_value(), arrival_yaw)", far)

    def test_return_interruption_discards_pending_stages(self):
        sources = read_exec_fsm_sources()
        status = fsm_function(sources["execution"], "motionStatusCallback")
        action = status[status.index("action_ && action_->action_id == message->action_id"):]
        self.assertRegex(action, r"if \(message->state == MotionStatus::SUCCEEDED\) \{\s+"
                                 r"changeFsmStateLocked\(\{FsmState::ActionSucceeded\}\)")
        self.assertIn("message->state == MotionStatus::FAILED || message->state == MotionStatus::CANCELLED", action)
        self.assertIn("failCurrentTask(generation, failure)", action)
        for name in ("enterEmergencyStop", "failCurrentTask"):
            abort = fsm_function(sources["lifecycle"], name)
            for effect in ("++task_generation_", "commands_.clear()", "action_.reset()", "resetTaskRuntimeLocked()"):
                self.assertIn(effect, abort)
        self.assertIn("resetCommandRuntimeLocked()", fsm_function(sources["lifecycle"], "resetTaskRuntimeLocked"))
        self.assertIn("pending_completion_.reset()", fsm_function(sources["lifecycle"], "resetCommandRuntimeLocked"))
        complete = fsm_function(sources["execution"], "execCompleteAction")
        self.assertLess(complete.index("if (completed.task_generation != task_generation_) return true;"),
                        complete.index("publishReturnTravel("))

    def test_alpha_terminal_preserves_async_input_and_local_controls(self):
        terminal = (
            ROOT
            / "ros_ws/ros_utils/src/diff_exec/src/nodes/"
            "operator_terminal_node.cpp"
        ).read_text(encoding="utf-8")
        for token in (
            "#include <poll.h>",
            "#include <termios.h>",
            "InputReadResult readLine(",
            "void redrawInputLocked() const",
            "void eraseLastUtf8Codepoint(",
            "consumePendingInputLocked(",
            "byte == 0x03",
            'terminal.readLine("Diff-Exec> ", command)',
            '"/stop", "stop",',
            "仅退出当前终端，不停止无人机任务",
        ):
            self.assertIn(token, terminal)
        self.assertNotIn("#include <readline", terminal)
        self.assertIn("[急停完成] 软制动已完成", terminal)
        self.assertNotIn(
            "[急停完成] 飞机已停稳，可以输入下一条指令",
            terminal,
        )
        main = terminal[terminal.index("int main("):]
        self.assertLess(
            main.index("quit_inputs.count(normalized)"),
            main.index("!terminal.monitorAvailable()"),
        )
        emit = terminal[
            terminal.index("void emit("):
            terminal.index("bool isPriorityLandingRequest(")
        ]
        self.assertIn('"\\r\\033[2K"', emit)
        self.assertIn("redrawInputLocked();", emit)


if __name__ == "__main__":
    unittest.main()

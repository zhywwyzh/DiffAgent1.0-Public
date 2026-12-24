"""DiffPaw → production C++ parser and event → FlightService contract tests.

Run with Python 3.10+, pydantic 2, PyYAML, g++ and pkg-config jsoncpp. No ROS master
or application bootstrap is needed.
"""
import ast
import importlib
from io import StringIO
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from pydantic import ValidationError

EXEC = Path(__file__).resolve().parents[1]
PAW = EXEC.parent / "DiffPaw"
PACKAGE = EXEC / "ros_ws/ros_utils/src/diff_exec"
SCHEMA = "diff_exec.tool_call/v1"
EVENT = "diff_exec.task_event/v1"

# Import the flight package in isolation from the full application's startup.
sys.path.insert(0, str(PAW / "src/copaw"))
from flight.exec_tools import (  # noqa: E402
    EXEC_CONTROL_NAMES,
    EXEC_FLIGHT_TOOL_NAMES,
    build_exec_tool_payload,
    classify_exec_outcome,
)
from flight.models import FLIGHT_TASK_NAME_BY_ID, FlightTaskEnvelope, FlightTaskStep  # noqa: E402
from flight.ros_bridge import FlightRosBridge  # noqa: E402
sys.path.pop(0)


class WireTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.probe = Path(directory.name) / "tool_call_probe"
        flags = subprocess.check_output(["pkg-config", "--cflags", "--libs", "jsoncpp"], text=True)
        subprocess.run([
            "g++", "-std=c++17", "-Wall", "-Wextra", "-pedantic", "-I", PACKAGE / "include",
            Path(__file__).with_name("tool_call_probe.cpp"),
            PACKAGE / "src/inference/text_command_planner.cpp", *flags.split(), "-o", cls.probe,
        ], check=True)

    def parse(self, wire):
        return json.loads(subprocess.check_output([self.probe], input=wire, text=True))

    def test_messages_and_registration(self):
        self.assertEqual(set(FLIGHT_TASK_NAME_BY_ID), {0, 1, 2, 4, 5, 6, 7})
        self.assertFalse((PAW / "uss_nav").exists())
        for path in ("ros_utils", "src/copaw/rtk", "data/rtk",
                     "src/copaw/agents/tools/pre_navigation.py", "src/copaw/agents/tools/amap_navigation.py"):
            self.assertFalse(os.path.lexists(PAW / path), path)
        package = PACKAGE.parent / "quadrotor_msgs"
        cmake = re.sub(r"#.*", "", (package / "CMakeLists.txt").read_text())
        registered = re.search(r"add_message_files\(\s*FILES\s+([^)]+)\)", cmake).group(1).split()
        self.assertFalse(os.path.lexists(package / "msg/GPSPosition.msg"))
        self.assertNotIn("GPSPosition.msg", registered)
        for name in ("ExecRequest.msg", "ExecResult.msg", "Px4ctrlState.msg"):
            self.assertTrue((package / "msg" / name).is_file(), name)
            self.assertEqual(registered.count(name), 1, name)

    def test_all_tools_and_controls(self):
        cases = {
            "basic_flight.translate": (dict(direction="backward_right", distance_m=3),
                                       dict(move="angled", mode="backward", side="right", yaw=45, distance=3)),
            "basic_flight.translate_clock": (dict(clock_hour=12, distance_m=2.5), dict(clock=12, distance=2.5)),
            "basic_flight.rotate": (dict(direction="right", angle_deg=180), dict(yaw=-180)),
            "basic_flight.rotate_clock": (dict(clock_hour=9), dict(clock=9, yaw=90)),
            "basic_flight.return": (dict(target="previous"), dict(target="previous")),
            "basic_flight.return_to_object": (dict(object="红椅"), dict(object="红椅", target="object")),
            "navigation.target": (dict(object="树", bearing="left", distance_m=1),
                                  dict(object="树", mode="side", side="left", distance=1)),
        }
        self.assertEqual(set(cases), EXEC_FLIGHT_TOOL_NAMES)
        self.assertEqual(EXEC_CONTROL_NAMES, {"takeoff", "landing", "emergency-stop"})
        request_id = 'copaw/会话/带"引号\\的步骤'
        for name, (args, expected) in cases.items():
            with self.subTest(name=name):
                wire = build_exec_tool_payload(request_id=request_id, tool_name=name, tool_input=args)
                self.assertEqual(json.loads(wire), dict(schema=SCHEMA, id=request_id, tool=name, arguments=args))
                result = self.parse(wire)
                self.assertTrue(result["accepted"])
                self.assertEqual(result["id"], request_id)
                self.assertEqual(result["request_id"], request_id)
                self.assertEqual(result["tool"], name)
                self.assertEqual({k: result[k] for k in expected}, expected)
        for name in (*EXEC_CONTROL_NAMES, "/stop", "stop"):
            control = "emergency-stop" if name in ("/stop", "stop") else name
            wire = build_exec_tool_payload(request_id=request_id, tool_name=name)
            self.assertEqual(json.loads(wire), dict(schema=SCHEMA, id=request_id, control=control))
            self.assertEqual(self.parse(wire)["control"], control)
            self.assertEqual(self.parse(wire)["id"], request_id)
        anonymous = self.parse(json.dumps(dict(schema=SCHEMA, control="landing")))
        self.assertEqual(anonymous["id"], "")
        self.assertEqual(anonymous["request_id"], "")

    def test_utf8_byte_limits_and_answers(self):
        for name, key, limit in (("respond.answer", "text", 4096),
                                 ("basic_flight.return_to_object", "object", 512),
                                 ("respond.answer", "id", 256)):
            with self.subTest(key=key):
                at_limit = "飞" * (limit // 3) + "x" * (limit % 3)
                for value in (at_limit, at_limit + "x", "x\0y", " \t\r"):
                    rid = value if key == "id" else "copaw/flight/step"
                    args = {"text": "已回答"} if key == "id" else {key: value}
                    kw = dict(request_id=rid, tool_name=name, tool_input=args)
                    if value == at_limit:
                        result = self.parse(build_exec_tool_payload(**kw))
                        self.assertEqual(result["id"], rid)
                        if name == "respond.answer":
                            self.assertEqual(result["answer"], args["text"])
                        else:
                            self.assertEqual(result["object"], value)
                    else:
                        with self.assertRaises(ValueError):
                            build_exec_tool_payload(**kw)
                        result = self.parse(json.dumps(dict(schema=SCHEMA, id=rid, tool=name, arguments=args)))
                        self.assertFalse(result["accepted"])
                        self.assertEqual(result["request_id"], "" if key == "id" else rid)

    def test_rejected_non_v1_and_invalid_arguments(self):
        for raw in ("前进1米", "stop", "look around", '[{"control":"landing"}]',
                    '[[1,2]]', '{"schema":"other","control":"landing"}'):
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    build_exec_tool_payload(request_id="step", fallback_prompt=raw)
                self.assertFalse(self.parse(raw)["accepted"])
        for name, args in (
            ("basic_flight.translate", dict(direction="up", distance_m=0)),
            ("basic_flight.rotate", dict(direction="right", angle_deg=181)),
            ("basic_flight.rotate_clock", dict(clock_hour=1.0)),
            ("basic_flight.rotate_clock", dict(clock_hour=True)),
            ("navigation.target", dict(object="chair", bearing="none", distance_m=1)),
            ("respond.answer", dict(text="ok", extra=True)),
            ("unknown", {}),
        ):
            with self.subTest(name=name, args=args):
                with self.assertRaises(ValueError):
                    build_exec_tool_payload(request_id="step", tool_name=name, tool_input=args)
                result = self.parse(json.dumps(dict(schema=SCHEMA, id="step", tool=name, arguments=args)))
                self.assertFalse(result["accepted"])
                self.assertEqual(result["request_id"], "step")
        raw = json.dumps(dict(schema=SCHEMA, id="external", tool="navigation.target",
                              arguments=dict(object="chair", bearing="none", distance_m=None)))
        result = self.parse(build_exec_tool_payload(request_id="step", fallback_prompt=raw))
        self.assertEqual(result["id"], "step")
        self.assertEqual(result["mode"], "basic")
        self.assertNotIn("distance", result)


class MonitorTests(unittest.TestCase):
    def test_terminal_outcomes(self):
        sources = "".join(p.read_text() for p in (PACKAGE / "src/exec_fsm").glob("*.cpp"))
        actual = set(re.findall(r"\[([\u4e00-\u9fff]*(?:失败|限制|取消|中止|拒绝|停止))\]", sources))
        failures = {"任务失败", "停止失败", "起飞失败", "降落失败", "降落中止", "拒绝",
                    "理解失败", "识别失败", "返回失败", "顶部估计失败", "高度限制",
                    "起飞已取消", "起飞任务已中止", "已取消"}
        self.assertEqual(failures, actual)
        for prefix in actual | failures | {"已停止", "失败", "错误", "超时"}:
            self.assertEqual(classify_exec_outcome(f"[{prefix}] 原因"), "fail", prefix)
        for prefix in ("已完成", "回答"):
            self.assertEqual(classify_exec_outcome(f"[{prefix}] 内容"), "done")
        self.assertIsNone(classify_exec_outcome("idle"))
        self.assertIsNone(classify_exec_outcome(""))
        self.assertEqual(classify_exec_outcome("running"), "running")

    def test_projection_failure_does_not_finish_the_command(self):
        search = (PACKAGE / "src/exec_fsm/target_search.cpp").read_text()
        branch = search.split("if (!plan.has_value()) {", 1)[1].split("\n  }", 1)[0]
        self.assertIn('failCurrentTask(generation, "[识别失败]', branch)
        self.assertIn("三维投影失败", branch)
        self.assertNotIn("finishCurrentCommand(", branch)

    def bridge(self, topic="/monitor/task_event"):
        self.events = []
        with patch.dict(os.environ, COPAW_EXEC_TASK_EVENT_TOPIC=topic, COPAW_AGENT_PROMPT_LOG_ENABLED="0"):
            bridge = FlightRosBridge(self.events.append)
        self.addCleanup(bridge.stop)
        bridge._enabled = True
        bridge._rospy = Mock()
        bridge._publisher = Mock()
        bridge._task_msg_cls = lambda: SimpleNamespace(header=SimpleNamespace())
        return bridge

    @staticmethod
    def envelope(step):
        return FlightTaskEnvelope(flight_session_id="s", chat_id="c", step_id=step,
                                  task_id=0, title=step, string=step, tool_name="takeoff")

    @staticmethod
    def event(bridge, rid, status, outcome):
        data = json.dumps(dict(schema=EVENT, request_id=rid, status=status, outcome=outcome))
        bridge._exec_task_event_callback(SimpleNamespace(data=data))

    def test_structured_only_active_ids_and_one_terminal(self):
        bridge = self.bridge("/custom/event")
        self.assertEqual(bridge.info()["exec_task_event_topic"], "/custom/event")
        first, second = self.envelope("a"), self.envelope("b")
        for envelope in (first, second):
            self.assertTrue(bridge.publish_task(envelope))
            message = bridge._publisher.publish.call_args.args[0]
            self.assertEqual(message.header.frame_id, envelope.request_id)
            self.assertEqual(json.loads(message.prompt)["id"], envelope.request_id)
        for rid in ("", "copaw/other/a", "copaw/s/unknown"):
            self.event(bridge, rid, "done", "[已完成]")
        for text in ("running", "[已完成] stale"):
            bridge._exec_task_outcome_callback(SimpleNamespace(data=text))
        with self.assertLogs("flight.ros_bridge", level="WARNING"):
            bridge._exec_task_event_callback(SimpleNamespace(data="{"))
        self.assertEqual(self.events, [])
        self.event(bridge, first.request_id, "running", "running")
        bridge._exec_command_status_callback(SimpleNamespace(data=1))
        self.event(bridge, second.request_id, "fail", "[拒绝] busy")
        self.event(bridge, first.request_id, "fail", "[已取消] STOP")
        self.event(bridge, first.request_id, "done", "[已完成] late")
        self.assertEqual([(e.step_id, e.status, e.detail) for e in self.events], [
            ("a", "running", "running"), ("b", "fail", "[拒绝] busy"), ("a", "fail", "[已取消] STOP"),
        ])

    def test_legacy_only_outcome_order(self):
        bridge = self.bridge("")
        for code, reason, status in ((1, "[降落中止] detail", "fail"), (2, "[停止失败] detail", "fail"),
                                     (1, "[已完成] ok", "done")):
            self.events.clear()
            bridge.publish_task(self.envelope("step"))
            bridge._exec_command_status_callback(SimpleNamespace(data=0))
            for text in ("[已完成] previous", "running", "running"):
                bridge._exec_task_outcome_callback(SimpleNamespace(data=text))
            bridge._exec_command_status_callback(SimpleNamespace(data=code))
            self.assertEqual([e.status for e in self.events], ["running"])
            bridge._exec_task_outcome_callback(SimpleNamespace(data=reason))
            self.assertEqual([(e.status, e.detail) for e in self.events], [("running", "running"), (status, reason)])

    def test_request_id_matches_trimmed_wire_without_changing_step_id(self):
        bridge = self.bridge()
        envelope = self.envelope("custom \t")
        self.assertTrue(bridge.publish_task(envelope))
        message = bridge._publisher.publish.call_args.args[0]
        self.assertEqual(json.loads(message.prompt)["id"], "copaw/s/custom")
        self.assertEqual(message.header.frame_id, "copaw/s/custom")
        self.event(bridge, "copaw/s/custom", "done", "[已完成]")
        self.assertEqual(self.events[0].step_id, "custom \t")


def isolated_modules():
    """Isolate application startup, chat, vision and toolkit dependencies."""
    package = ModuleType("contract_copaw")
    package.__path__ = [str(PAW / "src/copaw")]
    modules = {"contract_copaw": package}
    for name in ("app.console_push_store", "app.runner.manager", "app.runner.utils",
                 "agents.tools", "agents.tools.vision_analyze", "agents.tools.vision_analyze.settings",
                 "config", "constant", "vision"):
        modules["contract_copaw." + name] = MagicMock()
    for name in ("agentscope.message", "agentscope.tool"):
        modules[name] = MagicMock()
    for name in ("flight.models", "flight.exec_tools", "flight.ros_bridge"):
        modules["contract_copaw." + name] = sys.modules[name]
    modules["contract_copaw.vision"].is_background_vision_step.return_value = False
    modules["contract_copaw.agents.tools.vision_analyze"].extract_vision_failure_message.return_value = None
    return modules


def isolated_service():
    with patch.dict(sys.modules, isolated_modules()):
        service = importlib.import_module("contract_copaw.flight.service").FlightService()
    service._chat_manager = AsyncMock()
    service._chat_manager.get_chat.return_value = SimpleNamespace(meta={})
    service._vision_service.stop_jobs_for_session = AsyncMock()
    service._push_chat_update = AsyncMock()
    service._append_assistant_chat_message = AsyncMock()
    return service


class StartupTests(unittest.TestCase):
    def test_setup_order_and_missing_override(self):
        modules = isolated_modules()
        for name in ("click", "uvicorn", "contract_copaw.config.utils", "contract_copaw.utils.logging"):
            modules[name] = MagicMock()
        with patch.dict(sys.modules, modules):
            resolve = importlib.import_module("contract_copaw.cli.app_cmd")._resolve_setup_scripts
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "DiffPaw"
            system = root.parent / "noetic/setup.bash"
            scripts = [system, root.parent / "DiffExec/ros_ws/ros_utils/devel/setup.bash"]
            for path in [*scripts, root / "ros_utils/devel/setup.bash"]:
                path.parent.mkdir(parents=True)
                path.touch()
            self.assertEqual(resolve(repo_root=root, system_ros_setup=system, environ={}), scripts)
            override = {"COPAW_SOURCE_SETUP_SCRIPTS": f"{system}{os.pathsep}missing.bash"}
            with self.assertRaisesRegex(FileNotFoundError, "COPAW_SOURCE_SETUP_SCRIPTS.*missing.bash"):
                resolve(repo_root=root, environ=override)

    def test_native_event_topic_and_chat_subscriptions(self):
        ros = MagicMock()
        modules = {name: MagicMock() for name in ("nav_msgs.msg", "std_msgs.msg", "quadrotor_msgs.msg")}
        with patch.dict(sys.modules, rospy=ros, **modules):
            main = runpy.run_path(str(EXEC / "simulation/scripts/run_native_task.py"))["main"]
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ):
            argv = ["probe", "stop", "--output", directory]
            ros.myargv.return_value = argv
            os.environ["COPAW_EXEC_TASK_EVENT_TOPIC"] = ""
            with patch("sys.stderr", new_callable=StringIO) as stderr, self.assertRaises(SystemExit) as exc:
                main()
            self.assertEqual(exc.exception.code, 2)
            self.assertIn("COPAW_EXEC_TASK_EVENT_TOPIC must not be empty", stderr.getvalue())
            ros.init_node.assert_not_called()
            ros.Publisher.side_effect = StopIteration  # Stop after subscriptions, before publishing.
            del os.environ["COPAW_EXEC_TASK_EVENT_TOPIC"]
            for topic in ("/monitor/task_event", "/custom/events"):
                if topic == "/custom/events":
                    os.environ["COPAW_EXEC_TASK_EVENT_TOPIC"] = topic
                ros.Subscriber.reset_mock()
                with self.assertRaises(StopIteration):
                    main()
                self.assertIn(topic, [call.args[0] for call in ros.Subscriber.call_args_list])
            ros.myargv.return_value = argv + ["--chat"]
            ros.Subscriber.reset_mock()
            with self.assertRaises(StopIteration):
                main()
            self.assertEqual([call.args[0] for call in ros.Subscriber.call_args_list], ["/exec/chat/response"])


class PlanningTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        modules = isolated_modules()
        for name in ("app", "app.runner", "app.routers"):
            package = ModuleType("contract_copaw." + name)
            package.__path__ = [str(PAW / "src/copaw" / name.replace(".", "/"))]
            modules[package.__name__] = package
        for name in ("agents.model_factory", "agents.prompt", "agents.memory", "agents.modes",
                     "agents.background_runner", "agents.react_agent", "agents.skill_runtime",
                     "agents.utils.token_counting", "translator", "app.channels.schema", "config.utils",
                     "app.runner.planning_debug_dump", "app.runner.command_dispatch",
                     "app.runner.session", "app.runner.query_error_dump", "app.runner.plan_mode_logging",
                     "app.runner.execution_flow_logging"):
            modules["contract_copaw." + name] = MagicMock()
        for name in ("agentscope.pipeline", "agentscope_runtime.engine.schemas.agent_schemas",
                     "agentscope_runtime.engine.runner", "dotenv", "fastapi"):
            modules[name] = MagicMock()
        modules["contract_copaw.app.channels.schema"].DEFAULT_CHANNEL = "console"
        modules["agentscope_runtime.engine.runner"].Runner = object
        modules["fastapi"].APIRouter.return_value.post.return_value = lambda endpoint: endpoint
        with patch.dict(sys.modules, modules):
            cls.planning = importlib.import_module("contract_copaw.app.runner.planning")
            cls.runner = importlib.import_module("contract_copaw.app.runner.runner")
            cls.api = importlib.import_module("contract_copaw.app.routers.flight")
            cls.preview = importlib.import_module("contract_copaw.think_security.service")

    def test_native_actions_survive_plan_normalization(self):
        p = self.planning
        nav = p.PlanStep(title="桌子", tool_name="navigation.target",
                         tool_input=dict(object="桌子", bearing="front"))
        turn = p.PlanStep(title="左转", tool_name="basic_flight.rotate",
                          tool_input=dict(direction="left", angle_deg=90))
        camera = p.PlanStep(title="观察", tool_name="vision_analyze",
                            tool_input=dict(source="current_camera"))
        for query, steps in (
            ("飞到桌子", [nav]),
            ("导航到桌子", [nav]),
            ("飞到前方", [p.PlanStep(title="前进", tool_name="basic_flight.translate",
                                    tool_input=dict(direction="forward", distance_m=1))]),
            ("左转90度，然后观察前方", [turn, camera]),
            ("左转90度，看看右侧桌子上有什么", [nav, camera]),
            ("飞到桌子，左转90度，看看右侧桌子上有什么", [nav, turn, camera]),
        ):
            with self.subTest(query=query):
                normalized = p._normalize_execution_plan_steps(steps, user_query=query)
                self.assertEqual([s.tool_name for s in normalized], [s.tool_name for s in steps])
                self.assertEqual(normalized[0].tool_input, steps[0].tool_input)
        self.assertFalse(p._has_flight_or_navigation_mainline([camera]))
        mixed = [nav, p.PlanStep(title="转向右侧桌子"), camera]
        self.assertEqual(p._normalize_relative_observation_turn_steps(
            mixed, user_query="观察右侧桌子上有什么"), mixed)

    def test_indoor_scene_graph_navigation(self):
        p = self.planning
        for query, target in (("导航到会议室", "会议室"), ("Navigate to the lab", "lab")):
            with self.subTest(query=query):
                steps = p._normalize_execution_plan_steps(
                    [p.PlanStep(title=query, string=query)], user_query=query)
                self.assertEqual([s.task_id for s in steps], [6, 7])
                self.assertEqual([s.destination for s in steps], [target, target])
                self.assertEqual(steps[0].tool_input["destination"], target)
                self.assertIn(target, steps[1].string)
                self.assertTrue(all(s.tool_name is None for s in steps))

    def test_scene_search_preserves_each_destination_and_radius(self):
        p = self.planning
        for name in (None, "search_map", "map_navigation"):
            with self.subTest(tool=name):
                plan = []
                for target in ("前台", "会议室"):
                    plan.extend([
                        p.PlanStep(title=f"地图搜索{target}", task_id=6, destination=target,
                                   tool_name=name, tool_input={"max_distance": 50}),
                        p.PlanStep(title=f"飞到{target}"),
                    ])
                steps = p._normalize_execution_plan_steps(plan, user_query="先导航到前台，再导航到会议室")
                self.assertEqual([(s.task_id, s.destination) for s in steps],
                                 [(6, "前台"), (7, "前台"), (6, "会议室"), (7, "会议室")])
                self.assertEqual([s.tool_input for s in steps[::2]], [{"max_distance": 50}] * 2)

    async def test_followup_normalizes_without_losing_repeated_moves(self):
        p = self.planning
        move = p.PlanStep(title="前进", tool_name="basic_flight.translate",
                          tool_input=dict(direction="forward", distance_m=1))
        plan = p.ExecutionPlan(title="test", goal="goal", steps=[move, move])
        formatter = AsyncMock()
        with patch.object(p, "Msg", SimpleNamespace), \
             patch.object(p, "create_model_and_formatter", return_value=(AsyncMock(), formatter)), \
             patch.object(p, "_parse_execution_plan_response", return_value=plan):
            result = await p.generate_followup_execution_plan(
                original_user_query="前进", replan_instruction="再前进两次", tool_result="晴",
                completed_steps=[move], env_context="env", max_steps=3)
        self.assertIn("再前进两次", formatter.format.call_args.args[0][1].content)
        self.assertEqual([(s.tool_name, s.tool_input) for s in result.steps], [(move.tool_name, move.tool_input)] * 2)

    def test_followup_keeps_repeated_actions_but_deduplicates_queries(self):
        p = self.planning
        weather = p.PlanStep(title="天气", tool_name="get_weather", tool_input={"location": "深圳"})
        search = p.PlanStep(title="查找会议室", tool_name="search_map", tool_input={"destination": "会议室"})
        move = p.PlanStep(title="前进", tool_name="basic_flight.translate",
                          tool_input=dict(direction="forward", distance_m=1))
        names = (EXEC_FLIGHT_TOOL_NAMES | EXEC_CONTROL_NAMES) - {move.tool_name}
        actions = [move] + [p.PlanStep(title=name, tool_name=name) for name in sorted(names)]
        actions.append(p.PlanStep(title="stop", string=json.dumps(dict(schema=SCHEMA, control="emergency-stop"))))
        map_search = p._normalize_tool_plan_step(search)
        self.assertIsNone(map_search.tool_name)
        kept = p._prune_followup_plan_steps(
            actions * 2 + [weather, search, search, map_search, map_search],
            completed_steps=actions + [weather],
        )
        self.assertEqual(kept, actions * 2 + [search, map_search])

    async def test_previous_location_and_approval_status(self):
        runner = self.runner.AgentRunner()
        manager, chat = AsyncMock(), SimpleNamespace(id="chat", meta={})
        manager.get_or_create_chat.return_value = chat
        runner.set_chat_manager(manager)
        request = SimpleNamespace(session_id="s", user_id="u", channel="console", plan_confirm_enabled=True)
        self.runner._get_last_user_text.return_value = "返回上一位置"
        self.runner._is_command.return_value = False
        messages = [item async for item in runner.query_handler([], request)]
        self.assertEqual(len(messages), 1)
        pending = runner._load_pending_plan(chat)
        self.assertTrue(pending.plan.requires_confirmation)
        service = AsyncMock()
        runner.set_flight_service(service)
        for status in ("executing", "finished", "failed", "cancelled"):
            service.approve_session.return_value = SimpleNamespace(status=status, last_error="backend detail")
            with self.subTest(status=status), patch.object(self.runner.logger, "error") as log:
                ok = await runner._dispatch_pending_plan_to_flight_service(chat_id="chat", pending_plan=pending)
                self.assertEqual(ok, status in {"executing", "finished"})
                if not ok:
                    self.assertIn("backend detail", log.call_args.args)
                step, = service.create_session.call_args.kwargs["steps"]
                self.assertEqual((step.tool_name, step.tool_input), ("basic_flight.return", {"target": "previous"}))
        step = self.planning.PlanStep(title="test", string="Return to previous location",
                                      resolved_string=json.dumps(dict(schema=SCHEMA, control="landing")))
        self.assertEqual(runner._resolve_flight_step_string(step), step.resolved_string)

    async def test_request_tool_input(self):
        svc = AsyncMock()
        steps = [
            dict(string="takeoff", tool_name="takeoff"),
            dict(string="landing", tool_name="landing", tool_input=None),
            dict(string="return", tool_name="basic_flight.return", tool_input={"target": "previous"}),
        ]
        payload = self.api.CreateFlightSessionRequest(title="test", goal="test", steps=steps)
        await self.api.create_chat_flight_session("chat", payload, svc)
        self.assertEqual([s.tool_input for s in svc.create_session.call_args.kwargs["steps"]],
                         [{}, {}, {"target": "previous"}])
        for invalid in ([], "", 0, False):
            with self.subTest(value=invalid), self.assertRaises(ValidationError):
                self.api.FlightStepRequest(string="test", tool_input=invalid)

    def test_drone_instructions(self):
        for language in ("zh", "en"):
            directory = PAW / f"src/copaw/agents/md_files/{language}/drone"
            guide = (directory / "AGENTS.md").read_text()
            for token in (SCHEMA, "basic_flight.*", "navigation.target", "tool_input={}", *EXEC_CONTROL_NAMES):
                self.assertIn(token, guide, language)
            self.assertIn("[0, 1, 2, 4, 5, 6, 7]", (directory / "PLANNING_STRICT_FORMAT.md").read_text())
            preview = self.preview._build_messages_from_planning_prompt("test", language)
            self.assertTrue(preview[1]["content"].endswith((directory / "SECURITY.md").read_text().rstrip()))


class Sim2RealTests(unittest.TestCase):
    def test_vln_output(self):
        import yaml
        script = EXEC / "simulation/scripts/sim2real.py"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "generated.yaml"
            subprocess.run([sys.executable, script, "--vln", path], check=True)
            ros = yaml.safe_load(path.read_text())["ros"]
        self.assertEqual(ros["topics"]["rgb_topic"], "/simulation/rgb/raw")


class ServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        with patch.dict(os.environ, COPAW_EXEC_TASK_EVENT_TOPIC="/monitor/task_event",
                        COPAW_AGENT_PROMPT_LOG_ENABLED="0"):
            self.service = isolated_service()
        self.bridge = self.service._ros_bridge
        self.addCleanup(self.bridge.stop)
        self.bridge._enabled = True
        self.bridge._rospy = Mock()
        self.bridge._publisher = Mock()
        self.bridge._task_msg_cls = lambda: SimpleNamespace(header=SimpleNamespace())
        self.events = []
        self.bridge._on_status_event = self.events.append

    async def start(self, *steps):
        await self.service.create_session("chat", title="test", goal="goal", steps=list(steps))
        return await self.service.approve_session("chat")

    def current_request(self):
        return json.loads(self.bridge._publisher.publish.call_args.args[0].prompt)

    async def deliver(self, rid, status, detail):
        MonitorTests.event(self.bridge, rid, status, detail)
        return await self.service.ingest_status_event(self.events.pop())

    async def test_reapproval_preserves_terminal_session(self):
        for status in ("failed", "cancelled"):
            with self.subTest(status=status):
                await self.start(FlightTaskStep(string="first", tool_name="takeoff"),
                                 FlightTaskStep(string="second", tool_name="landing"))
                if status == "failed":
                    session = await self.deliver(self.current_request()["id"], "fail", "[起飞失败] test")
                else:
                    session = await self.service.cancel_session("chat")
                before = session.model_dump()
                count = self.bridge._publisher.publish.call_count
                result = await self.service.approve_session("chat")
                self.assertEqual(result.status, status)
                self.assertEqual(result.model_dump(), before)
                self.assertEqual(self.bridge._publisher.publish.call_count, count)

    async def test_native_tool_overrides_hover_and_condition_text(self):
        for text in ("Hover for 1 second", "If visible else terminate"):
            with self.subTest(text=text):
                session = await self.start(FlightTaskStep(string=text, tool_name="basic_flight.rotate",
                                                          tool_input=dict(direction="left", angle_deg=45)))
                self.assertEqual(session.status, "executing")
                self.assertEqual(self.current_request()["tool"], "basic_flight.rotate")

    async def test_explicit_v1_without_tool_name_still_stops(self):
        raw = json.dumps(dict(schema=SCHEMA, tool="basic_flight.return", arguments=dict(target="previous")))
        await self.start(FlightTaskStep(string=raw))
        self.assertEqual(self.current_request()["tool"], "basic_flight.return")
        await self.service.cancel_session("chat")
        self.assertEqual(self.current_request()["control"], "emergency-stop")

    async def test_cancel_during_local_tool_ignores_late_result(self):
        async def cancel_before_return(step):
            await self.service.cancel_session("chat")
            return "late result"

        self.service._run_tool_step = cancel_before_return
        self.service._replan_after_tool_step = AsyncMock()
        for tool in ("get_weather", "vision_analyze"):
            with self.subTest(tool=tool):
                session = await self.start(FlightTaskStep(string=tool, tool_name=tool, replan_instruction="next"),
                                           FlightTaskStep(string="next", tool_name="takeoff"))
                self.assertEqual(session.status, "cancelled")
                self.assertEqual([s.status for s in session.steps], ["fail", "pending"])
                self.service._append_assistant_chat_message.assert_not_awaited()
                self.service._replan_after_tool_step.assert_not_awaited()
                self.bridge._publisher.publish.assert_not_called()

    async def test_cancel_local_observation_does_not_stop_another_chat(self):
        async def finish(**kwargs):
            await self.service.cancel_session("chat")
            return SimpleNamespace(tool_input={}), "late observation"

        await self.service.create_session("other", title="flight", goal="test", steps=[
            FlightTaskStep(string="takeoff", tool_name="takeoff"),
        ])
        await self.service.approve_session("other")
        self.service._vision_service.finish_observation = finish
        session = await self.start(FlightTaskStep(string="finish", tool_name="finish_video_observation"),
                                   FlightTaskStep(string="next", tool_name="landing"))
        self.assertEqual(session.status, "cancelled")
        self.service._append_assistant_chat_message.assert_not_awaited()
        self.assertEqual(self.bridge._publisher.publish.call_count, 1)
        await self.service.cancel_session("other")
        self.assertEqual(self.current_request()["control"], "emergency-stop")

    async def test_cancel_during_replan_does_not_commit_followup(self):
        async def cancel_before_replan_returns(**kwargs):
            await self.service.cancel_session("chat")
            return [FlightTaskStep(string="new", tool_name="takeoff")]

        self.service._run_tool_step = AsyncMock(return_value="sunny")
        self.service._replan_after_tool_step = cancel_before_replan_returns
        session = await self.start(FlightTaskStep(string="weather", tool_name="get_weather", replan_instruction="next"),
                                   FlightTaskStep(string="old", tool_name="landing"))
        self.assertEqual((session.status, session.auto_replan_count), ("cancelled", 0))
        self.assertEqual([s.string for s in session.steps], ["weather", "old"])
        self.assertEqual(session.steps[0].detail, "Cancelled by user")
        updates = self.service._push_chat_update.await_args_list
        self.assertFalse(any("auto-replanned" in call.args[1] for call in updates))
        self.bridge._publisher.publish.assert_not_called()

    async def test_both_replanners_use_only_done_steps(self):
        service = self.service
        service._chat_manager.get_chat.return_value = SimpleNamespace(
            meta={}, session_id="s", user_id="u", channel="console")
        service._run_tool_step = AsyncMock(return_value="晴")
        replan = AsyncMock(return_value=SimpleNamespace(steps=[
            FlightTaskStep(string="takeoff", tool_name="takeoff")]))
        session = await service.create_session(
            "chat", title="test", goal="goal",
            steps=[
                FlightTaskStep(string="vision", tool_name="vision_analyze"),
                FlightTaskStep(string="weather", tool_name="get_weather", replan_instruction="继续"),
            ],
        )
        with patch.dict(service.ingest_vision_event.__globals__, generate_followup_execution_plan=replan):
            await service.approve_session("chat")
            event = SimpleNamespace(id="v", chat_id="chat", flight_session_id=session.id,
                                    step_id=session.steps[0].id, status="result", title="观察",
                                    payload={}, summary="有", replan_instruction="继续", model_dump=Mock())
            await service.ingest_vision_event(event)
        self.assertEqual(replan.await_count, 2)
        for call, titles in zip(replan.await_args_list, [["vision"], ["vision", "weather"]]):
            self.assertEqual([s.string for s in call.kwargs["completed_steps"]], titles)
        self.assertEqual(session.steps[2].status, "running")

    async def test_weather_errors_fail_before_replanning(self):
        self.service._replan_after_tool_step = AsyncMock()
        cause = "天气查询失败：无数据"
        self.service._run_tool_step = AsyncMock(return_value=cause)
        with self.assertLogs("contract_copaw.flight.service", level="ERROR"):
            session = await self.start(
                FlightTaskStep(string="天气", tool_name="get_weather", replan_instruction="继续"),
                FlightTaskStep(string="next", tool_name="takeoff"))
        self.assertEqual((session.status, session.last_error), ("failed", cause))
        self.assertEqual([s.status for s in session.steps], ["fail", "pending"])
        self.assertEqual(session.steps[0].detail, cause)
        self.service._replan_after_tool_step.assert_not_awaited()
        self.bridge._publisher.publish.assert_not_called()

    async def test_negative_query_results_are_not_errors(self):
        for text in ("今天没有降雨", "检测到多个地点：\n- 西湖：查询失败（无数据）\n请补充省市。"):
            self.service._run_tool_step = AsyncMock(return_value=text)
            session = await self.start(FlightTaskStep(string="天气", tool_name="get_weather"))
            self.assertEqual((session.status, session.steps[0].detail), ("finished", text))

    async def test_video_panel_and_manual_recording(self):
        service = self.service
        job = SimpleNamespace(id="record", stop_policy="manual")
        service._vision_service.start_background_job = AsyncMock(return_value=job)
        service._vision_service.finish_observation = AsyncMock(return_value=(job, "看到桌子"))
        with tempfile.TemporaryDirectory() as directory, \
             patch.dict(service._manual_recording_dir.__globals__, WORKING_DIR=Path(directory)), \
             patch.dict(os.environ, ENABLE_MEDIA_PANEL="true"):
            idle = await service.get_media_panel_snapshot("chat")
            self.assertEqual(set(idle), {"panel_enabled", "video"})
            self.assertIs(idle["panel_enabled"], True)
            self.assertEqual(idle["video"]["status"], "idle")
            started = await service.start_manual_recording("chat")
            self.assertEqual(started["status"], "recording")
            self.assertEqual((await service.get_media_panel_snapshot("chat"))["video"], started)
            stopped = await service.stop_manual_recording("chat")
            self.assertEqual((stopped["status"], stopped["last_summary"]), ("stopped", "看到桌子"))
            os.environ["ENABLE_MEDIA_PANEL"] = "false"
            self.assertEqual(await service.get_media_panel_snapshot("chat"), {"panel_enabled": False, "video": stopped})

    async def test_local_answer_requires_validated_text(self):
        for args, cause in (({}, "missing"), ({"text": "飞" * 1366}, "4096"),
                            ({"text": "ok", "extra": True}, "unexpected")):
            with self.subTest(cause=cause):
                session = await self.start(FlightTaskStep(string="wrong", title="title", tool_name="respond.answer",
                                                          tool_input=args),
                                           FlightTaskStep(string="next", tool_name="landing"))
                self.assertEqual((session.status, session.steps[0].status), ("failed", "fail"))
                self.assertIn(cause, session.last_error)
        session = await self.start(FlightTaskStep(string="wrong", tool_name="respond.answer",
                                                  tool_input={"text": "  已回答  "}))
        self.assertEqual((session.status, session.steps[0].detail), ("finished", "已回答"))
        self.service._push_chat_update.assert_any_await("chat", "已回答")
        self.bridge._publisher.publish.assert_not_called()

    async def test_cancel_between_preparation_and_publish(self):
        async def cancel_after_completion(chat_id, text):
            if text.startswith("Step done:"):
                await self.service.cancel_session(chat_id)

        self.service._push_chat_update = cancel_after_completion
        session = await self.start(FlightTaskStep(string="answer", tool_name="respond.answer", tool_input={"text": "answer"}),
                                   FlightTaskStep(string="next", tool_name="takeoff"))
        self.assertEqual(session.status, "cancelled")
        self.assertEqual([s.status for s in session.steps], ["done", "fail"])
        self.bridge._publisher.publish.assert_not_called()

    async def test_stale_completion_and_dispatch_while_another_step_runs(self):
        session = await self.start(FlightTaskStep(string="answer", tool_name="respond.answer", tool_input={"text": "answer"}),
                                   FlightTaskStep(string="next", tool_name="takeoff"),
                                   FlightTaskStep(string="last", tool_name="landing"))
        before = session.model_dump()
        await self.service._complete_step("chat", session.id, session.steps[0].id, detail="late")
        await self.service._dispatch_prepared_step("chat", session.id, session.steps[2])
        self.assertEqual(session.model_dump(), before)
        self.assertEqual(self.bridge._publisher.publish.call_count, 1)

    async def test_invalid_step_fails_without_ros(self):
        for text, task_id, cause in (("前进1米", 0, "自由文本"), ('[{"control":"landing"}]', 0, "JSON 数组"),
                                     ("[[1,2,3]]", 7, "JSON 数组")):
            step = FlightTaskStep(string=text, task_id=task_id)
            session = await self.start(step)
            self.assertEqual((session.status, session.steps[0].status), ("failed", "fail"))
            self.assertIn(cause, session.last_error)
            self.assertEqual(session.last_error, session.steps[0].detail)
            self.bridge._publisher.publish.assert_not_called()

    async def test_advance_then_independent_emergency_stop(self):
        session = await self.start(FlightTaskStep(string="first", tool_name="takeoff"),
                                   FlightTaskStep(string="second", tool_name="emergency-stop"))
        first = self.current_request()
        await self.deliver(first["id"], "running", "running")
        await self.deliver(first["id"], "done", "[已完成] 起飞")
        stop = self.current_request()
        self.assertEqual(stop["control"], "emergency-stop")
        self.assertEqual(stop["id"], f"copaw/{session.id}/{session.steps[1].id}")
        result = await self.deliver(stop["id"], "done", "[已完成] 急停已确认")
        self.assertEqual(result.status, "finished")
        self.assertEqual([s.status for s in result.steps], ["done", "done"])

    async def test_cancel_and_stop_have_distinct_ids(self):
        await self.start(FlightTaskStep(string="first", tool_name="takeoff"))
        first = self.current_request()
        session = await self.service.cancel_session("chat")
        stop = self.current_request()
        self.assertTrue(stop["id"].startswith(f"copaw/{session.id}/cancel_"))
        self.assertEqual(stop["control"], "emergency-stop")
        await self.deliver(first["id"], "fail", "[已取消] 已急停")
        await self.deliver(stop["id"], "running", "running")
        result = await self.deliver(stop["id"], "fail", "[停止失败] adapter")
        self.assertEqual(result.status, "cancelled")
        self.assertEqual(result.steps[0].detail, "Cancelled by user")
        self.assertEqual(result.last_error, "[停止失败] adapter")

    async def test_successful_stop_keeps_cancelled_plan_terminal(self):
        await self.start(FlightTaskStep(string="first", tool_name="takeoff"),
                         FlightTaskStep(string="second", tool_name="landing"))
        await self.service.cancel_session("chat")
        stop = self.current_request()
        result = await self.deliver(stop["id"], "done", "[已完成] 急停已确认")
        self.assertEqual(result.status, "cancelled")
        self.assertEqual([s.status for s in result.steps], ["fail", "pending"])
        self.assertIsNone(result.last_error)
        self.assertEqual(self.bridge._publisher.publish.call_count, 2)

    async def test_replaced_chat_session_cannot_take_old_failure(self):
        step = FlightTaskStep(string="step", tool_name="landing")
        await self.start(step)
        old = self.current_request()
        await self.start(step)
        current = self.current_request()
        self.assertIsNone(await self.deliver(old["id"], "fail", "[已取消] replaced"))
        result = await self.deliver(current["id"], "fail", "[降落中止] manual")
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.last_error, "[降落中止] manual")


if __name__ == "__main__":
    unittest.main()

"""DiffPaw → production C++ parser and event → FlightService contract tests.

Run with Python 3.10+, pydantic 2, g++ and pkg-config jsoncpp. No ROS master
or application bootstrap is needed.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, Mock, patch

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
from flight.models import FlightTaskEnvelope, FlightTaskStep  # noqa: E402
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
        for name in ("ExecRequest.msg", "ExecResult.msg"):
            packages = [PAW / "ros_utils/src/quadrotor_msgs", PACKAGE.parent / "quadrotor_msgs"]
            self.assertEqual(*(p.joinpath("msg", name).read_bytes() for p in packages))
            for p in packages:
                self.assertIn(name, p.joinpath("CMakeLists.txt").read_text().split())
        self.assertIn("AgentPrompt.msg", packages[0].joinpath("CMakeLists.txt").read_text().split())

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
        for raw in ("前进1米", "stop", "look around", '[{"position":[1,2],"distance":1}]',
                    '[[120,30]]', '{"schema":"other","control":"landing"}'):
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


def isolated_service():
    """Load the actual service, isolating unrelated chat, vision and toolkit imports."""
    import importlib

    package = ModuleType("contract_copaw")
    package.__path__ = [str(PAW / "src/copaw")]
    modules = {"contract_copaw": package}
    for name in ("app.console_push_store", "app.runner.manager", "app.runner.utils",
                 "agents.tools", "agents.tools.vision_analyze", "agents.tools.vision_analyze.settings",
                 "config", "constant", "vision"):
        modules["contract_copaw." + name] = MagicMock()
    for name in ("agentscope.message", "agentscope.tool"):
        modules[name] = MagicMock()
    for name in ("flight", "flight.models", "flight.exec_tools", "flight.ros_bridge"):
        modules["contract_copaw." + name] = sys.modules[name]
    modules["contract_copaw.vision"].is_background_vision_step.return_value = False
    with patch.dict(sys.modules, modules):
        service = importlib.import_module("contract_copaw.flight.service").FlightService()
    service._chat_manager = AsyncMock()
    service._chat_manager.get_chat.return_value = SimpleNamespace(meta={})
    service._vision_service.stop_jobs_for_session = AsyncMock()
    service._push_chat_update = AsyncMock()
    service._append_assistant_chat_message = AsyncMock()
    return service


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

    async def test_invalid_step_fails_without_ros(self):
        for text, task_id, cause in (("前进1米", 0, "自由文本"), ('[{"position":[1,2]}]', 3, "航点"),
                                     ("[[1,2,3]]", 7, "航点")):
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

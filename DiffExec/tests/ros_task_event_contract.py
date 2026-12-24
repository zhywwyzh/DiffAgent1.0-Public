"""Run the real FlightRosBridge and diff_exec_fsm against a private ROS master.

Source the built Noetic workspace, set VLN_ALPHA_TEST_BIN_DIR if necessary and
run this file directly. No autopilot, live camera, or model is used.
"""
import asyncio
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
from queue import Queue
import signal
import subprocess
import sys
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

import yaml
from rosmaster.master import Master

from test_alpha_vlm_grounding import BOX, CompletionHandler
from test_diffpaw_contract import EXEC, SCHEMA, EVENT, FlightTaskEnvelope, FlightTaskStep, isolated_service

BIN = Path(os.environ.get("VLN_ALPHA_TEST_BIN_DIR", EXEC / "ros_ws/ros_utils/devel/lib/diff_exec"))


class TaskEventContract(unittest.TestCase):
    def test_empty_event_topic_is_rejected(self):
        master = Master(port=0)
        master.start()
        self.addCleanup(master.stop)
        config = EXEC / "simulation/config/exec.yaml"
        env = dict(os.environ, ROS_MASTER_URI=master.uri, ROS_IP="127.0.0.1",
                   COPAW_EXEC_TASK_EVENT_TOPIC="")
        for command in ([BIN / "diff_exec_fsm", f"_config_path:={config}"],
                        [BIN / "diff_exec_terminal"]):
            with self.subTest(node=command[0].name):
                result = subprocess.run(command, env=env, input="", text=True, capture_output=True)
                self.assertEqual(result.returncode, 2)
                self.assertIn("COPAW_EXEC_TASK_EVENT_TOPIC must not be empty", result.stderr)

    def test_request_lifecycle(self):
        master = Master(port=0)
        master.start()
        self.addCleanup(master.stop)
        env = patch.dict(os.environ, ROS_MASTER_URI=master.uri, ROS_IP="127.0.0.1",
                         COPAW_AGENT_PROMPT_LOG_ENABLED="0", COPAW_EXEC_TASK_EVENT_TOPIC="/test/events")
        env.start()
        self.addCleanup(env.stop)
        import rospy
        from diff_exec.msg import MotionCommand, MotionStatus
        from mavros_msgs.msg import RCIn, State
        from nav_msgs.msg import Odometry
        from quadrotor_msgs.msg import ExecRequest, Px4ctrlState
        from sensor_msgs.msg import Image, PointCloud2
        from sensor_msgs.point_cloud2 import create_cloud_xyz32
        from std_msgs.msg import Header, Int32, String

        server = ThreadingHTTPServer(("127.0.0.1", 0), CompletionHandler)
        server.posts = []
        server.responses = ["false", None, BOX, "false"]
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        config = yaml.safe_load((EXEC / "simulation/config/exec.yaml").read_text())
        config["ros"]["topics"]["rgb_topic"] = "/test/rgb"
        config["policy"]["mission"]["model_warmup_enabled"] = False
        config["policy"]["search"].update(max_yaw_search=0, max_z_search=0)
        path = Path(directory.name) / "config.yaml"
        path.write_text(yaml.safe_dump(config))

        events, actions, raw, connected = Queue(), Queue(), Queue(), Queue()
        service = isolated_service()
        bridge = service._ros_bridge
        bridge._on_status_event = events.put
        bridge.start()
        self.assertTrue(bridge.enabled)
        self.addCleanup(rospy.signal_shutdown, "contract test complete")
        feedback = rospy.Publisher("/exec/adapter/status", MotionStatus, queue_size=10)
        state = rospy.Publisher("/mavros/state", State, queue_size=10)
        rc = rospy.Publisher("/mavros/rc/in", RCIn, queue_size=10)
        px4 = rospy.Publisher("/px4ctrl/state", Px4ctrlState, queue_size=10)
        odom = rospy.Publisher("/drone_0_visual_slam/odom", Odometry, queue_size=10)
        rgb = rospy.Publisher("/test/rgb", Image, queue_size=10)
        cloud = rospy.Publisher("/simulation/cloud", PointCloud2, queue_size=10)
        motion = rospy.Subscriber("/exec/adapter/command", MotionCommand, actions.put)
        event_sub = rospy.Subscriber("/test/events", String, lambda m: raw.put(json.loads(m.data)))
        peers = (bridge._publisher, event_sub, feedback, motion, state, rc, px4, odom, rgb, cloud)
        sensors = False
        armed = False

        def monitor_tick(_):
            # Drive synthetic sensor frames from the FSM's existing monitor clock.
            if not sensors:
                if all(p.get_num_connections() for p in peers):
                    connected.put(True)
                return
            header = Header(stamp=rospy.Time.now(), frame_id="world")
            state.publish(State(connected=True, armed=armed, mode="OFFBOARD"))
            rc.publish(RCIn(channels=[1500] * 4 + [1900, 1900]))
            px4.publish(Px4ctrlState(state=Px4ctrlState.AUTO_HOVER))
            pose = Odometry(header=header)
            pose.pose.pose.orientation.w = 1
            pose.pose.pose.position.z = 1
            odom.publish(pose)
            rgb.publish(Image(header=header, width=640, height=480, encoding="bgr8",
                              step=1920, data=bytes(1920 * 480)))
            cloud.publish(create_cloud_xyz32(header, [(2, 0, 1)]))

        ticks = rospy.Subscriber("/monitor/command_status", Int32, monitor_tick)
        node = subprocess.Popen([BIN / "diff_exec_fsm", "_config_path:=" + str(path),
                                 f"_model_url:=http://127.0.0.1:{server.server_port}/v1"])
        self.addCleanup(node.wait)
        self.addCleanup(node.send_signal, signal.SIGINT)
        self.addCleanup(bridge.stop)
        for subscriber in (ticks, motion, event_sub):
            self.addCleanup(subscriber.unregister)
        connected.get()

        def submit(step, name, **args):
            envelope = FlightTaskEnvelope(flight_session_id="ros", chat_id="test", step_id=step,
                                          task_id=0, title=step, string=step, tool_name=name, tool_input=args)
            self.assertTrue(bridge.publish_task(envelope))

        def expect(step, status, prefix):
            event = events.get()
            self.assertEqual((event.step_id, event.status), (step, status))
            self.assertEqual(event.raw_payload["request_id"], "copaw/ros/" + step)
            self.assertTrue(event.detail.startswith(prefix), event.detail)

        def stop_command():
            command = actions.get()
            self.assertEqual(command.kind, MotionCommand.STOP)
            return command.action_id

        def acknowledge(action_id, result=MotionStatus.SUCCEEDED):
            feedback.publish(MotionStatus(action_id=action_id, state=result, reason="test adapter"))

        invalid = dict(schema=SCHEMA, id="invalid", tool="basic_flight.rotate", arguments={})
        bridge._publisher.publish(ExecRequest(prompt=json.dumps(invalid)))
        rejection = raw.get()
        self.assertEqual(rejection, dict(schema=EVENT, request_id="invalid", status="fail",
                                         outcome="[理解失败] 工具调用格式或参数无效，未执行动作"))
        submit("rejected", "landing")
        expect("rejected", "running", "running")
        expect("rejected", "fail", "[拒绝]")
        submit("first", "emergency-stop")
        expect("first", "running", "running")
        old = stop_command()
        submit("second", "emergency-stop")
        expect("first", "fail", "[已取消]")
        expect("second", "running", "running")
        current = stop_command()
        acknowledge(old)
        acknowledge(current, MotionStatus.FAILED)
        expect("second", "fail", "[停止失败]")
        submit("stop", "emergency-stop")
        expect("stop", "running", "running")
        acknowledge(stop_command())
        expect("stop", "done", "[已完成] 急停")
        submit('quoted"步骤', "respond.answer", text='你好 "ROS"\n下一行')
        expect('quoted"步骤', "running", "running")
        expect('quoted"步骤', "done", '[回答] 你好 "ROS"\n下一行')

        sensors = True
        acknowledge(stop_command())  # sensor initialization
        for step, status, prefix in (("missing", "fail", "[识别失败] 地面"),
                                     ("model", "fail", "[识别失败] 视觉模型"),
                                     ("visible", "done", "[已完成] 地面")):
            submit(step, "navigation.target", object="椅子", bearing="none")
            expect(step, "running", "running")
            expect(step, status, prefix)

        armed = True
        # Exercise the actual probe with its own request ID and ROS subscriptions.
        output = Path(directory.name) / "probe"
        script = EXEC / "simulation/scripts/run_native_task.py"
        probe = subprocess.Popen([sys.executable, script, "/stop", "--output", output])
        acknowledge(stop_command())
        self.assertEqual(probe.wait(), 0)
        self.assertTrue(json.loads((output / "result.json").read_text())["success"])
        submit("exhausted", "navigation.target", object="椅子", bearing="none")
        expect("exhausted", "running", "running")
        acknowledge(stop_command())
        expect("exhausted", "fail", "[识别失败] 搜索耗尽")
        self.assertEqual(len(server.posts), len(server.responses))

        async def run_session():
            service._loop = asyncio.get_running_loop()
            bridge._on_status_event = service.handle_status_event_threadsafe
            finished = asyncio.Event()
            service._vision_service.stop_jobs_for_session.side_effect = lambda *a, **kw: finished.set()
            await service.create_session("chat", title="contract", goal="test", steps=[
                FlightTaskStep(string="forward", tool_name="basic_flight.translate",
                               tool_input=dict(direction="forward", distance_m=1)),
                FlightTaskStep(string="stop", tool_name="emergency-stop"),
            ])
            await service.approve_session("chat")
            for kind in (MotionCommand.STOP, MotionCommand.NAVIGATE, MotionCommand.STOP):
                command = await asyncio.to_thread(actions.get)
                self.assertEqual(command.kind, kind)
                acknowledge(command.action_id)
            await finished.wait()
            session = await service.get_session("chat")
            self.assertEqual(session.status, "finished")
            self.assertEqual([s.status for s in session.steps], ["done", "done"])
            self.assertIn("急停已确认", session.steps[-1].detail)

        asyncio.run(run_session())
        with subprocess.Popen([BIN / "diff_exec_terminal"], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True) as terminal:
            for alias in ("stop", "/stop"):
                terminal.stdin.write(alias + "\n")
                terminal.stdin.flush()
                acknowledge(stop_command())
                for line in terminal.stdout:
                    if "[急停完成]" in line:
                        break
                else:
                    self.fail("terminal did not acknowledge " + alias)
            terminal.stdin.write("/quit\n")
            terminal.stdin.flush()
            self.assertEqual(terminal.wait(), 0)


if __name__ == "__main__":
    unittest.main()

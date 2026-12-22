"""Exercise real bridge command ownership and fault latching without ROS installed."""
import copy
import importlib.util
import math
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace as N
import unittest
from unittest.mock import Mock, patch


class Message:
    def __init__(self):
        self.header = N(stamp=N(to_sec=lambda: CLOCK[0]), frame_id="")
        self.position = N(x=0.0, y=0.0, z=1.0)
        self.velocity = N(x=0.0, y=0.0, z=0.0)
        self.acceleration = copy.deepcopy(self.velocity)
        self.jerk = copy.deepcopy(self.velocity)
        self.yaw = self.yaw_dot = 0.0
        self.pose = N(pose=N(position=self.position, orientation=N(x=0.,y=0.,z=0.,w=1.)))
        self.twist = N(twist=N(linear=self.velocity))


class Response:
    def __init__(self, success, message):
        self.success, self.message = success, message


CLOCK = [10.0]
stubs = {}
rospy = ModuleType("rospy")
rospy.get_time = lambda: CLOCK[0]
rospy.Time = N(now=lambda: N(to_sec=lambda: CLOCK[0]))
rospy.logerr = lambda *_: None
rospy.loginfo = lambda *_: None
stubs['rospy'] = rospy
for package, names in {
    'geometry_msgs.msg': ['Point'],
    'mavros_msgs.msg': ['ExtendedState','RCIn','State'],
    'nav_msgs.msg': ['Odometry'],
    'quadrotor_msgs.msg': ['PositionCommand','Px4ctrlState','TakeoffLand'],
    'std_msgs.msg': ['Empty'],
    'sensor_msgs.msg': ['CompressedImage','PointCloud2'],
    'std_srvs.srv': ['SetBool','SetBoolResponse','Trigger','TriggerResponse'],
}.items():
    module = ModuleType(package)
    for name in names:
        setattr(module, name, Response if name.endswith('Response') else Message)
    stubs[package] = module
Message.TAKEOFF, Message.LAND = 1, 2
with patch.dict(sys.modules, stubs):
    path = Path(__file__).resolve().parents[1]/'ros/diff_exec_unity_bridge/scripts/so3_flight_state.py'
    spec = importlib.util.spec_from_file_location('simulation_flight', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)


class FlightStateTests(unittest.TestCase):
    def setUp(self):
        CLOCK[0] = 10.
        with patch.object(module, 'Point', lambda x, y, z: N(x=x, y=y, z=z)), patch.multiple(
                rospy, create=True, get_param=lambda _, default: default, Duration=float,
                Publisher=Mock(), Subscriber=Mock(), Service=Mock(), Timer=Mock(), on_shutdown=Mock()):
            f = module.FlightState()
        f.odom, f.was_ready, f.startup_ready_hold = Message(), True, .5
        self.published = {}
        for name in ['cmd','state','mav','extended','rc','odom']:
            setattr(f,'pub_'+name,N(publish=lambda value, n=name:self.published.__setitem__(n,copy.deepcopy(value))))
        self.f = f
        self.refresh_feedback()

    def refresh_feedback(self):
        self.f.odom_time = self.f.sensor_time = self.f.heartbeat_time = CLOCK[0]
        self.f.rgb_time = self.f.cloud_time = CLOCK[0]

    def tick_fresh(self):
        CLOCK[0] += .25
        self.refresh_feedback()
        self.f.tick(None)

    def test_startup_yaw_steps_from_feedback_and_settles_at_final_goal(self):
        self.f.was_ready = False
        self.f.yaw = math.pi
        q = self.f.odom.pose.pose.orientation
        for measured, expected in [(0,30), (0,30), (30,60), (60,90), (90,120), (120,150), (155,180)]:
            q.z, q.w = math.sin(math.radians(measured)/2), math.cos(math.radians(measured)/2)
            self.tick_fresh()
            self.assertAlmostEqual(math.degrees(self.published['cmd'].yaw), expected)
            self.assertEqual(self.f.yaw, math.pi)
            self.assertFalse(self.f.was_ready)
        q.z, q.w = 1., 0.
        for _ in range(3):
            self.tick_fresh()
        self.assertTrue(self.f.was_ready)
        self.f.yaw = 0.
        self.tick_fresh()
        self.assertEqual(self.published['cmd'].yaw, 0.)

    def test_startup_yaw_uses_shortest_arc_and_leaves_commands_alone(self):
        self.f.was_ready = False
        self.f.yaw = math.radians(110)
        q = self.f.odom.pose.pose.orientation
        q.z, q.w = math.sin(math.radians(-85)), math.cos(math.radians(-85))
        self.tick_fresh()
        self.assertAlmostEqual(math.degrees(self.published['cmd'].yaw), -200)
        self.f.mode = 'command'
        self.f.command = Message()
        self.f.command.yaw = .42
        self.f.command_time = CLOCK[0]
        self.f.tick(None)
        self.assertEqual(self.published['cmd'].yaw, .42)

    def test_timer_join_follows_ros_shutdown_even_without_another_clock_tick(self):
        hooks, events = [], []
        timer = N(shutdown=lambda: events.append('stop'), join=lambda: events.append('join'))

        def spin():
            # Noetic runs client shutdown hooks before setting is_shutdown().
            for hook in hooks:
                hook()
            events.append('shutdown')

        with patch.object(module, 'Point', Mock()), patch.multiple(
                rospy, create=True, init_node=Mock(), get_param=lambda _, default: default,
                Duration=float, Publisher=Mock(), Subscriber=Mock(), Service=Mock(),
                Timer=Mock(return_value=timer), on_shutdown=hooks.append, spin=spin):
            module.main()
        self.assertEqual(events, ['stop', 'shutdown', 'join'])

    def test_queued_callbacks_cannot_publish_after_timer_stop(self):
        self.f.timer = Mock()
        self.f.stop_timer()
        self.f.timer.shutdown.assert_called_once_with()
        self.f.tick(None)
        self.f.on_odom(Message())
        self.assertEqual(self.published, {})

    def test_startup_frame_blip_does_not_freeze_falling_position(self):
        self.f.was_ready = False
        self.f.odom.position.z = .4
        self.f.tick(None)
        CLOCK[0] += .6
        self.f.tick(None)
        self.assertFalse(self.f.fault)
        self.assertFalse(self.published['mav'].connected)
        self.assertEqual(self.published['cmd'].position.z, 1.)

    def test_duplicate_or_old_dynamics_stamps_do_not_regress_pose_history(self):
        msg = Message()
        msg.header.stamp = N(to_sec=lambda: 10.)
        msg.position.x = 1
        self.f.on_odom(msg)
        CLOCK[0] += .1
        for stamp in (10., 9., float('nan'), float('inf')):
            other = Message()
            other.header.stamp = N(to_sec=lambda: stamp)
            other.position.x = 9
            self.f.on_odom(other)
            self.assertEqual(self.published['odom'].pose.pose.position.x, 1)
            self.assertEqual(self.f.odom_time, 10.)
        self.f.on_odom(Message())
        self.assertEqual(self.f.odom_time, CLOCK[0])

    def test_zero_epoch_does_not_make_unreceived_feedback_fresh(self):
        keys = ('odom_time', 'sensor_time', 'rgb_time', 'cloud_time', 'heartbeat_time')
        for key in keys:
            setattr(self.f, key, .1)
        self.assertTrue(self.f.fresh(.2))
        for key in keys:
            setattr(self.f, key, 0.)
            self.assertFalse(self.f.fresh(.2), key)
            setattr(self.f, key, .1)

    def test_initial_stop_cannot_override_unsettled_spawn(self):
        self.f.was_ready = False
        cmd = Message(); cmd.position.z = .4
        self.f.on_command(cmd)
        self.assertIsNone(self.f.command)
        self.assertEqual(self.f.hold.z, 1.)
        self.assertFalse(self.f.reset_fault(None).success)

    def test_startup_requires_continuous_feedback_and_settled_pose(self):
        self.f.was_ready = False
        self.f.tick(None)
        self.assertFalse(self.published['mav'].connected)
        CLOCK[0] += .6
        self.f.odom_time = self.f.sensor_time = self.f.heartbeat_time = CLOCK[0]
        self.f.rgb_time = self.f.cloud_time = CLOCK[0]
        self.f.tick(None)
        self.assertTrue(self.published['mav'].connected)
        CLOCK[0] += .6
        self.f.tick(None)
        self.assertTrue(self.f.fault)

    def test_sensor_loss_latches_hold_and_discards_old_command(self):
        self.f.on_command(Message())
        self.f.tick(None)
        CLOCK[0] += .6
        self.f.tick(None)
        self.assertTrue(self.f.fault)
        self.assertIsNone(self.f.command)
        self.assertFalse(self.published['mav'].connected)
        self.f.odom_time = self.f.sensor_time = self.f.heartbeat_time = CLOCK[0]
        self.f.rgb_time = self.f.cloud_time = CLOCK[0]
        self.f.on_command(Message())
        self.assertIsNone(self.f.command)
        self.assertFalse(self.f.reset_fault(None).success)
        CLOCK[0] += .6
        self.f.odom_time = self.f.sensor_time = self.f.heartbeat_time = CLOCK[0]
        self.f.rgb_time = self.f.cloud_time = CLOCK[0]
        self.assertTrue(self.f.reset_fault(None).success)
        self.assertEqual(self.f.mode,'hover')
        self.assertIsNone(self.f.command)

    def test_stale_heartbeat_prevents_reset(self):
        self.f.fault = True
        CLOCK[0] += 1.
        self.f.odom_time = self.f.sensor_time = CLOCK[0]
        self.assertFalse(self.f.reset_fault(None).success)

    def test_default_fault_stays_latched_despite_sustained_recovery(self):
        self.assertFalse(self.f.auto_recover_fault)
        self.assertEqual(self.f.fault_recovery_hold, 1.)
        CLOCK[0] += .5
        self.f.tick(None)
        for _ in range(8):
            self.tick_fresh()
        self.assertTrue(self.f.fault)
        self.assertIsNone(self.f.recovery_since)
        self.assertFalse(self.published['mav'].connected)

    def test_auto_recovery_keeps_hold_and_only_accepts_new_commands(self):
        self.f.auto_recover_fault = True
        old = Message()
        old.position.x = 9.
        self.f.on_command(old)
        self.f.odom.position.x = 1.
        CLOCK[0] += .5
        self.f.tick(None)
        self.assertTrue(self.f.fault)
        self.assertIsNone(self.f.command)
        self.assertEqual(self.f.mode, 'hover')
        self.assertEqual(self.published['cmd'].position.x, 1.)
        self.assertFalse(self.published['mav'].connected)

        self.f.odom.position.x = 1.05
        with patch.object(rospy, 'loginfo') as log:
            for _ in range(4):
                self.tick_fresh()
                self.assertFalse(self.published['mav'].connected)
            self.tick_fresh()
            self.assertTrue(self.published['mav'].connected)
            self.tick_fresh()
            log.assert_called_once()
        self.assertFalse(self.f.fault)
        self.assertIsNone(self.f.recovery_since)
        self.assertIsNone(self.f.command)
        self.assertEqual(self.f.command_time, 0.)
        self.assertEqual(self.f.mode, 'hover')
        self.assertEqual(self.published['cmd'].position.x, 1.)
        new = Message()
        new.position.x = 3.
        self.f.on_command(new)
        self.f.tick(None)
        self.assertEqual(self.published['cmd'].position.x, 3.)

    def test_second_dropout_restarts_the_full_recovery_window(self):
        self.f.auto_recover_fault = self.f.fault = True
        self.f.fault_recovery_hold = .75
        for _ in range(3):
            self.tick_fresh()
        self.assertIsNotNone(self.f.recovery_since)
        CLOCK[0] += .25
        self.refresh_feedback()
        self.f.rgb_time -= .5
        self.f.tick(None)
        self.assertIsNone(self.f.recovery_since)
        for _ in range(3):
            self.tick_fresh()
            self.assertFalse(self.published['mav'].connected)
        self.tick_fresh()
        self.assertTrue(self.published['mav'].connected)

    def test_unsettled_position_speed_or_yaw_interrupts_recovery(self):
        self.f.auto_recover_fault = self.f.fault = True
        for reason in ('position', 'speed', 'yaw'):
            with self.subTest(reason=reason):
                self.tick_fresh()
                self.assertIsNotNone(self.f.recovery_since)
                if reason == 'position':
                    self.f.odom.position.x = .1
                elif reason == 'speed':
                    self.f.odom.velocity.y = .15
                else:
                    self.f.odom.pose.pose.orientation = N(x=0., y=0., z=math.sin(.04), w=math.cos(.04))
                for _ in range(5):
                    self.tick_fresh()
                self.assertIsNone(self.f.recovery_since)
                self.assertTrue(self.f.fault)
                self.assertFalse(self.published['mav'].connected)
                self.f.odom = Message()

    def test_rejected_planner_stream_blocks_recovery_until_strictly_idle(self):
        self.f.auto_recover_fault = self.f.fault = True
        self.tick_fresh()
        for _ in range(6):
            self.f.on_command(Message())
            self.tick_fresh()
            self.assertIsNone(self.f.command)
            self.assertIsNone(self.f.recovery_since)
            self.assertFalse(self.published['mav'].connected)
        self.tick_fresh()  # Exactly 0.5 s since the last rejected command.
        self.assertIsNone(self.f.recovery_since)
        self.tick_fresh()
        self.assertEqual(self.f.recovery_since, CLOCK[0])
        self.assertTrue(self.f.fault)

    def test_manual_reset_clears_pending_auto_recovery(self):
        self.f.auto_recover_fault = self.f.fault = True
        self.tick_fresh()
        self.assertIsNotNone(self.f.recovery_since)
        self.assertTrue(self.f.reset_fault(None).success)
        self.assertIsNone(self.f.recovery_since)
        self.tick_fresh()
        self.assertTrue(self.published['mav'].connected)

    def test_nonfinite_command_is_not_forwarded(self):
        cmd = Message(); cmd.position.x = float('nan')
        self.f.on_command(cmd)
        self.assertIsNone(self.f.command)

    def test_landing_needs_measured_settling_before_ground(self):
        self.f.mode = 'land'; self.f.hold.z = .1
        self.f.tick(None)
        self.assertTrue(self.f.armed)
        for step in range(10):
            CLOCK[0] += .1
            self.f.odom_time = self.f.sensor_time = self.f.heartbeat_time = CLOCK[0]
            self.f.rgb_time = self.f.cloud_time = CLOCK[0]
            self.f.odom.position.z = .1
            self.f.tick(None)
        self.assertEqual(self.f.mode,'ground')
        self.assertFalse(self.f.armed)

    def test_source_odometry_is_not_mutated(self):
        msg = Message(); msg.header.frame_id = '/world'
        self.f.on_odom(msg)
        self.assertEqual(msg.header.frame_id,'/world')
        self.assertEqual(self.published['odom'].header.frame_id,'world')

    def test_startup_odom_keeps_configured_hover_target(self):
        msg = Message(); msg.position.z = .4
        self.f.on_odom(msg)
        self.f.tick(None)
        self.assertEqual(self.published['cmd'].position.z, 1.)

    def test_terminal_hover_keeps_target_until_dynamics_converges(self):
        cmd = Message(); cmd.position.x = 2.; cmd.yaw = .5
        self.f.on_command(cmd)
        self.f.odom.position.x = 1.7
        CLOCK[0] += .3
        self.f.tick(None)
        self.assertEqual(self.f.mode, 'hover')
        self.assertEqual(self.published['cmd'].position.x, 2.)
        self.assertEqual(self.published['cmd'].yaw, .5)

    def test_yaw_stream_timeout_retains_position_anchor_and_brakes_heading(self):
        cmd = Message(); cmd.position.x = 2.; cmd.yaw = 1.; cmd.yaw_dot = .2
        self.f.on_command(cmd)
        self.f.odom.position.x = 1.7
        self.f.odom.pose.pose.orientation = N(x=0.,y=0.,z=math.sin(.15),w=math.cos(.15))
        CLOCK[0] += .3
        self.f.tick(None)
        self.assertEqual(self.published['cmd'].position.x,2.)
        self.assertAlmostEqual(self.published['cmd'].yaw,.3)

    def test_moving_command_timeout_brakes_at_measured_position(self):
        cmd = Message(); cmd.position.x = 2.; cmd.velocity.x = 1.
        self.f.on_command(cmd)
        self.f.odom.position.x = 1.7
        CLOCK[0] += .3
        self.f.tick(None)
        self.assertEqual(self.published['cmd'].position.x, 1.7)

    def test_missing_cloud_alone_latches_fault(self):
        self.f.tick(None)
        CLOCK[0] += .6
        self.f.odom_time = self.f.sensor_time = self.f.heartbeat_time = self.f.rgb_time = CLOCK[0]
        self.f.tick(None)
        self.assertTrue(self.f.fault)
        self.assertFalse(self.published['mav'].connected)


if __name__ == '__main__': unittest.main()

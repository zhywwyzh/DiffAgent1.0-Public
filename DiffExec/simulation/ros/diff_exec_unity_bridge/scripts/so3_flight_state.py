#!/usr/bin/env python3
"""Simulated flight state and command ownership; this is not a PX4 emulator.

Only SO3 dynamics supplies motion feedback. Unity supplies sensor freshness.
Planner commands cannot bypass a latched sensor/heartbeat fault.
"""
import copy
import math
import threading

import rospy
from geometry_msgs.msg import Point
from mavros_msgs.msg import ExtendedState, RCIn, State
from nav_msgs.msg import Odometry
from quadrotor_msgs.msg import PositionCommand, Px4ctrlState, TakeoffLand
from sensor_msgs.msg import CompressedImage, PointCloud2
from std_msgs.msg import Empty
from std_srvs.srv import SetBool, SetBoolResponse, Trigger, TriggerResponse


class FlightState:
    def __init__(self):
        self.lock = threading.RLock()
        self.stopping = False
        self.odom = None
        self.last_forwarded_stamp = -1.0
        self.odom_time = self.sensor_time = self.heartbeat_time = 0.0
        self.rgb_time = self.cloud_time = 0.0
        self.command = None
        self.command_time = 0.0
        self.planner_command_time = 0.0
        # ROS processes start asynchronously: the first observed position may
        # already have fallen before the controller connected. Keep the scene's
        # configured initial target instead of freezing that startup transient.
        self.hold = Point(float(rospy.get_param("~init_x", 0.0)),
                          float(rospy.get_param("~init_y", 0.0)),
                          float(rospy.get_param("~init_z", 1.0)))
        self.yaw = float(rospy.get_param("~init_yaw", 0.0))
        if not math.isfinite(self.yaw):
            raise ValueError("init_yaw must be finite radians")
        self.mode = "hover"
        self.armed = True  # Default is an already-hovering SO3 simulation.
        self.fault = False
        self.auto_recover_fault = rospy.get_param("~auto_recover_fault", False)
        if not isinstance(self.auto_recover_fault, bool):
            raise ValueError("auto_recover_fault must be a boolean")
        self.fault_recovery_hold = float(rospy.get_param("~fault_recovery_hold", 1.0))
        if not math.isfinite(self.fault_recovery_hold) or self.fault_recovery_hold < 0:
            raise ValueError("fault_recovery_hold must be finite and nonnegative")
        self.recovery_since = None
        self.was_ready = False
        self.startup_ready_since = None
        self.startup_ready_hold = float(rospy.get_param("~startup_ready_hold", 1.0))
        if not math.isfinite(self.startup_ready_hold) or not .1 <= self.startup_ready_hold <= 10.:
            raise ValueError("startup_ready_hold must be finite seconds in [0.1, 10]")
        self.stable_since = None
        self.ground = float(rospy.get_param("~ground_height", 0.1))
        self.takeoff_height = float(rospy.get_param("~takeoff_height", 1.0))
        self.timeout = float(rospy.get_param("~feedback_timeout", 0.5))
        self.slew = float(rospy.get_param("~vertical_speed", 0.3))
        self.pub_cmd = rospy.Publisher("/simulation/so3/position_cmd", PositionCommand, queue_size=5)
        self.pub_state = rospy.Publisher("/px4ctrl/state", Px4ctrlState, queue_size=5)
        self.pub_mav = rospy.Publisher("/mavros/state", State, queue_size=5)
        self.pub_extended = rospy.Publisher("/mavros/extended_state", ExtendedState, queue_size=5)
        self.pub_rc = rospy.Publisher("/mavros/rc/in", RCIn, queue_size=5)
        self.pub_odom = rospy.Publisher("/drone_0_visual_slam/odom", Odometry, queue_size=20)
        rospy.Subscriber("/simulation/dynamics/odom", Odometry, self.on_odom, queue_size=20)
        rospy.Subscriber("/simulation/observation_odom", Odometry, self.on_sensor, queue_size=5)
        rospy.Subscriber("/simulation/rgb/compressed", CompressedImage, self.on_rgb, queue_size=5)
        rospy.Subscriber("/simulation/cloud", PointCloud2, self.on_cloud, queue_size=5)
        rospy.Subscriber("/drone_0_planning/pos_cmd", PositionCommand, self.on_command, queue_size=5)
        rospy.Subscriber("/drone_0_traj_server/heartbeat", Empty, self.on_heartbeat, queue_size=5)
        rospy.Subscriber("/px4ctrl/takeoff_land", TakeoffLand, self.on_flight, queue_size=5)
        rospy.Service("/simulation/arm", SetBool, self.arm)
        rospy.Service("/simulation/reset_fault", Trigger, self.reset_fault)
        self.timer = rospy.Timer(rospy.Duration(0.01), self.tick)
        rospy.on_shutdown(self.stop_timer)

    def stop_timer(self):
        # Drain a running callback before rospy unregisters the publishers.
        # Timer.shutdown() alone cannot wake a thread waiting for /clock.
        with self.lock:
            self.stopping = True
            self.timer.shutdown()

    @staticmethod
    def now():
        return rospy.get_time()

    def fresh(self, now):
        return all(t > 0 and 0 <= now - t < self.timeout for t in
                   [self.odom_time, self.sensor_time, self.rgb_time, self.cloud_time, self.heartbeat_time])

    def current_heading(self):
        q = self.odom.pose.pose.orientation
        return math.atan2(2*(q.w*q.z+q.x*q.y), 1-2*(q.y*q.y+q.z*q.z))

    def set_hold(self):
        if self.odom:
            self.hold = copy.deepcopy(self.odom.pose.pose.position)
            self.yaw = self.current_heading()

    def hover_settled(self):
        p, v = self.odom.pose.pose.position, self.odom.twist.twist.linear
        heading = self.current_heading()
        yaw_error = abs(math.atan2(math.sin(heading-self.yaw), math.cos(heading-self.yaw)))
        return (math.sqrt((p.x-self.hold.x)**2+(p.y-self.hold.y)**2+(p.z-self.hold.z)**2) < .1
                and math.sqrt(v.x*v.x+v.y*v.y+v.z*v.z) < .15 and yaw_error < math.radians(3))

    def on_odom(self, msg):
        p, v = msg.pose.pose.position, msg.twist.twist.linear
        if not all(math.isfinite(x) for x in [p.x, p.y, p.z, v.x, v.y, v.z]):
            return
        with self.lock:
            stamp = msg.header.stamp.to_sec()
            # A discrete /clock tick can cover more than one simulator sample.
            # Forward a measured state once per timestamp, never forge new times
            # or regress the pose history used for image interpolation.
            if self.stopping or not math.isfinite(stamp) or stamp <= self.last_forwarded_stamp:
                return
            self.last_forwarded_stamp = stamp
            self.odom, self.odom_time = msg, self.now()
            if self.hold is None:
                self.set_hold()
            out = copy.deepcopy(msg)
            out.header.frame_id, out.child_frame_id = "world", "body"
            self.pub_odom.publish(out)

    def on_sensor(self, msg):
        with self.lock:
            age = self.now() - msg.header.stamp.to_sec()
            if 0 <= age < self.timeout:
                self.sensor_time = self.now()

    def on_heartbeat(self, _):
        with self.lock:
            self.heartbeat_time = self.now()

    def on_rgb(self, msg):
        with self.lock:
            if msg.data and 0 <= self.now() - msg.header.stamp.to_sec() < self.timeout:
                self.rgb_time = self.now()

    def on_cloud(self, msg):
        with self.lock:
            if msg.width > 0 and msg.header.frame_id == "world" and 0 <= self.now() - msg.header.stamp.to_sec() < self.timeout:
                self.cloud_time = self.now()

    def on_command(self, msg):
        with self.lock:
            self.planner_command_time = self.now()
            self.recovery_since = None
            if not self.was_ready or self.fault or not self.armed or self.mode not in ("hover", "command"):
                return
            values = [getattr(vector, axis) for vector in
                      [msg.position, msg.velocity, msg.acceleration, msg.jerk] for axis in "xyz"]
            if not all(math.isfinite(x) for x in values + [msg.yaw, msg.yaw_dot]):
                return
            if self.fresh(self.now()):
                self.command, self.command_time = copy.deepcopy(msg), self.now()
                self.mode = "command"

    def on_flight(self, msg):
        with self.lock:
            if not self.was_ready or not self.odom or self.fault or not self.fresh(self.now()):
                return
            if msg.takeoff_land_cmd == TakeoffLand.TAKEOFF and self.mode == "ground" and self.armed:
                self.set_hold()
                self.mode = "takeoff"
            elif msg.takeoff_land_cmd == TakeoffLand.LAND and self.armed and self.mode == "hover":
                self.set_hold()
                self.mode = "land"
            self.stable_since = None

    def arm(self, request):
        with self.lock:
            if self.mode != "ground":
                return SetBoolResponse(False, "Arming changes are only available on the simulated ground")
            self.armed = request.data
            return SetBoolResponse(True, "Simulated arming updated")

    def _clear_fault(self):
        self.fault = False
        self.command = None
        self.command_time = 0.0
        self.recovery_since = None

    def reset_fault(self, _):
        with self.lock:
            if not self.was_ready:
                return TriggerResponse(False, "Initial hover has not settled; wait for startup readiness")
            if not self.fresh(self.now()):
                return TriggerResponse(False, "Fresh SO3, Unity and planner feedback required")
            if self.fault and self.now() - self.planner_command_time < 0.5:
                return TriggerResponse(False, "Cancel the old task/STOP and wait for the planner command stream to become idle before reset")
            self._clear_fault()
            self.mode = "hover" if self.armed else "ground"
            self.set_hold()
            return TriggerResponse(True, "Fault reset; submit a new task explicitly")

    def tick(self, _):
        with self.lock:
            if self.stopping or not self.odom:
                return
            now = self.now()
            ready = self.fresh(now)
            if not self.was_ready:
                # Camera import/connection and SO3 startup are asynchronous. A
                # single early frame must not arm fault latching or let an
                # initialization STOP freeze a still-falling initial position.
                self.startup_ready_since = (self.startup_ready_since or now) if ready and self.hover_settled() else None
                ready = bool(self.startup_ready_since is not None and now-self.startup_ready_since >= self.startup_ready_hold)
            if ready:
                self.was_ready = True
            elif self.was_ready and not self.fault:
                self.fault = True
                self.command = None
                self.mode = "hover" if self.armed else "ground"
                self.set_hold()
                ages = {name: round(now - getattr(self, name), 3) for name in
                        ('odom_time', 'sensor_time', 'rgb_time', 'cloud_time', 'heartbeat_time')}
                recovery = ("Waiting for fresh feedback, settled hover and idle planner for automatic recovery."
                            if self.auto_recover_fault else "Reset /simulation/reset_fault after recovery.")
                rospy.logerr("Simulation feedback lost; SO3 hold latched. Ages=%s. %s", ages, recovery)
            if self.fault and self.auto_recover_fault:
                idle = now - self.planner_command_time > self.timeout
                can_recover = ready and idle and self.hover_settled()
                self.recovery_since = (self.recovery_since or now) if can_recover else None
                if self.recovery_since is not None and now - self.recovery_since >= self.fault_recovery_hold:
                    self._clear_fault()
                    self.mode = "hover"
                    rospy.loginfo("Simulation feedback fault automatically cleared after %.2f s of fresh feedback, "
                                  "settled hover and idle planner. Holding position; submit a new task.",
                                  self.fault_recovery_hold)
            if self.mode == "command" and now - self.command_time > 0.25:
                # traj_server deliberately ends its stream after a terminal
                # zero-derivative hover. Keep that target so SO3 can settle;
                # capturing the still-converging measurement froze endpoint error.
                terminal = (self.command is not None and all(abs(getattr(vector, axis)) < 1e-3 for vector in
                                    [self.command.velocity, self.command.acceleration, self.command.jerk]
                                    for axis in "xyz"))
                if terminal:
                    target = copy.deepcopy(self.command.position)
                    if abs(self.command.yaw_dot) < 1e-3:
                        self.yaw = self.command.yaw
                    else:
                        # Stop a timed-out turn at measured yaw, while preserving
                        # its zero-linear-derivative position anchor.
                        self.set_hold()
                    self.hold = target
                else:
                    self.set_hold()
                self.command = None
                self.mode = "hover"
            cmd = copy.deepcopy(self.command) if self.mode == "command" else PositionCommand()
            if self.mode != "command":
                if self.mode in ("takeoff", "land"):
                    target = self.takeoff_height if self.mode == "takeoff" else self.ground
                    self.hold.z += max(-self.slew*0.01, min(self.slew*0.01, target-self.hold.z))
                    v = self.odom.twist.twist.linear
                    settled = abs(self.odom.pose.pose.position.z-target) < 0.08 and math.sqrt(v.x*v.x+v.y*v.y+v.z*v.z) < 0.12
                    self.stable_since = (self.stable_since or now) if settled else None
                    if self.stable_since and now-self.stable_since > 0.6:
                        if self.mode == "land":
                            self.mode, self.armed = "ground", False
                        else:
                            self.mode = "hover"
                cmd.position = copy.deepcopy(self.hold)
                cmd.yaw = self.yaw
                # Approach the initial heading from measured yaw. Settling still
                # compares against the final goal, including a 180-degree turn.
                if not self.was_ready:
                    heading = self.current_heading()
                    delta = math.atan2(math.sin(self.yaw-heading), math.cos(self.yaw-heading))
                    step = math.radians(30)
                    if abs(delta) > step:
                        cmd.yaw = heading + math.copysign(step, delta)
            cmd.header.stamp = rospy.Time.now()
            cmd.header.frame_id = "world"
            self.pub_cmd.publish(cmd)
            state = Px4ctrlState()
            state.header.stamp = rospy.Time.now()
            state.state = {"ground": 1, "hover": 2, "command": 3, "takeoff": 4, "land": 5}[self.mode]
            self.pub_state.publish(state)
            mav = State()
            mav.header = state.header
            mav.connected, mav.armed, mav.mode = ready and not self.fault, self.armed, "OFFBOARD"
            self.pub_mav.publish(mav)
            ext = ExtendedState()
            ext.header = state.header
            ext.landed_state = {"ground": 1, "takeoff": 3, "land": 4}.get(self.mode, 2)
            self.pub_extended.publish(ext)
            rc = RCIn()
            rc.header = state.header
            rc.channels = [1500, 1500, 1500, 1500, 2000, 2000, 1500, 1500]
            self.pub_rc.publish(rc)


def main():
    rospy.init_node("so3_flight_state")
    state = FlightState()
    rospy.spin()
    # Only now is rospy's shutdown flag set. Rate.sleep can exit even when
    # the clock publisher stopped before this node received its signal.
    state.timer.join()


if __name__ == "__main__":
    main()

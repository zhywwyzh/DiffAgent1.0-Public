"""Run in a sourced simulation build. Uses an isolated ROS master and actual
adapter, planner, trajectory server and SO3. A separate server exercises a
known curved trajectory without feeding it to SO3.
"""
import math
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import threading

from rosmaster.master import Master

ROOT = Path(__file__).resolve().parents[2]
LAUNCH = """<launch>
  <param name="use_sim_time" value="true"/>
  <node pkg="diff_exec_unity_bridge" type="monotonic_clock.py" name="clock"/>
  <include file="$(find diff_exec_unity_bridge)/launch/so3.launch">
    <arg name="init_x" value="0"/><arg name="init_y" value="0"/><arg name="init_z" value="1.54"/>
  </include>
  <include file="$(find diff_exec_unity_bridge)/launch/planner.launch">
    <arg name="map_size_x" value="30"/><arg name="map_size_y" value="30"/>
  </include>
  <node pkg="diff_exec" type="diff_exec_planner_adapter" name="adapter" output="screen">
    <rosparam command="load" file="{config}"/>
  </node>
  <node pkg="diff_planner" type="traj_server" name="bearing_probe">
    <remap from="~heartbeat" to="/drone_0_traj_server/heartbeat"/>
    <remap from="/position_cmd" to="/bearing_probe/command"/>
    <param name="traj_server/yaw_dot_max" value="1.04719755"/>
    <param name="traj_server/yaw_dot_dot_max" value="2.0943951"/>
    <param name="initial_yaw" value="0.785398163"/>
  </node>
</launch>"""


def exercise():
    import rospy
    from diff_exec.msg import MotionCommand as M, MotionStatus, PlannerExecution
    from mavros_msgs.msg import State
    from nav_msgs.msg import Odometry
    from quadrotor_msgs.msg import PositionCommand
    from sensor_msgs import point_cloud2
    from sensor_msgs.msg import CompressedImage, PointCloud2
    from std_msgs.msg import Header

    rospy.init_node("motion_handover_test", disable_signals=True)
    data, status, execution, references, curve = {}, {}, {}, [], []
    changed = threading.Condition()

    def odometry(sample):
        with changed:
            data["odom"] = sample
            changed.notify_all()

    subscriptions = [
        rospy.Subscriber("/drone_0_visual_slam/odom", Odometry, odometry),
        rospy.Subscriber("/mavros/state", State, lambda m: data.update(ready=m.connected)),
        rospy.Subscriber("/exec/adapter/status", MotionStatus, lambda m: status.update({m.action_id: m})),
        rospy.Subscriber("/exec/planner/execution", PlannerExecution,
                         lambda m: execution.setdefault(m.action_id, []).append(m)),
        rospy.Subscriber("/drone_0_planning/pos_cmd", PositionCommand, references.append),
        rospy.Subscriber("/bearing_probe/command", PositionCommand, curve.append),
    ]
    pub = rospy.Publisher("/exec/adapter/command", M, queue_size=10)
    probe = rospy.Publisher("/bearing_probe/execution", PlannerExecution, queue_size=1)
    camera = rospy.Publisher("/simulation/observation_odom", Odometry, queue_size=1)
    rgb = rospy.Publisher("/simulation/rgb/compressed", CompressedImage, queue_size=1)
    cloud = rospy.Publisher("/simulation/cloud", PointCloud2, queue_size=1)

    def sensors(_):
        if "odom" in data:
            sample = data["odom"]
            camera.publish(sample)
            rgb.publish(CompressedImage(header=sample.header, data=b"fixture"))
            cloud.publish(point_cloud2.create_cloud_xyz32(
                Header(stamp=sample.header.stamp, frame_id="world"), [(0., 4., 1.5)]))

    sensor_timer = rospy.Timer(rospy.Duration(.05), sensors)

    def wait(predicate, label):
        with changed:
            if not changed.wait_for(predicate, 20):
                raise AssertionError((label, status, list(execution)))

    def yaw():
        q = data["odom"].pose.pose.orientation
        return math.atan2(2*(q.w*q.z + q.x*q.y), 1-2*(q.y*q.y + q.z*q.z))

    def send(kind, policy, point, heading):
        m = M(kind=kind, yaw_policy=policy)
        m.header.stamp = rospy.Time.now()
        m.action_id = m.header.stamp.to_nsec()
        m.target_pose.position.x, m.target_pose.position.y, m.target_pose.position.z = point
        m.target_pose.orientation.z = math.sin(heading/2)
        m.target_pose.orientation.w = math.cos(heading/2)
        pub.publish(m)
        return m.action_id

    def done(action):
        wait(lambda: action in status and status[action].state != MotionStatus.RUNNING, "completion")
        assert status[action].state == MotionStatus.SUCCEEDED, status[action].reason
        print("completed", action, "yaw", round(yaw(), 4), "segments", len(execution[action]))

    wait(lambda: data.get("ready") and "odom" in data and pub.get_num_connections()
         and probe.get_num_connections(), "startup")
    # x = t/2 - 2, y = -x²/2. Pass through the goal's XY while still 1 m below it.
    path = PlannerExecution(motion_kind=M.NAVIGATE, yaw_policy=M.APPROACH, yaw_reference=math.pi/4)
    path.target.z = 1.
    path.trajectory.order = 5
    path.trajectory.duration = [4.5]
    path.trajectory.coef_x = [0., 0., 0., 0., .5, -2.]
    path.trajectory.coef_y = [0., 0., 0., -.125, 1., -2.]
    path.trajectory.coef_z = [0.] * 6
    path.trajectory.start_time = rospy.Time.now()
    probe.publish(path)

    approach = send(M.NAVIGATE, M.APPROACH, (1.25, -.25, 1.54), -.71)
    done(approach)
    bearing = execution[approach][0].yaw_reference
    assert abs(bearing - math.atan2(-.25, 1.25)) < .02
    assert all(x.yaw_reference == bearing for x in execution[approach])
    target = execution[approach][-1].target
    last = [m for m in references if math.hypot(target.x-m.position.x, target.y-m.position.y) > .3][-1]
    bearing = math.atan2(target.y-last.position.y, target.x-last.position.x)
    assert abs(last.yaw - bearing) < .02
    assert abs(yaw() - bearing) < .09
    first_hold = len(references)
    # Bench segment translated in XY: rise from 1.54 to 1.93, then fly
    # (+4.20, -0.80, -0.41) with the old observation yaw of -0.71.
    hold = send(M.NAVIGATE, M.HOLD, (1.25, -.25, 1.93), 2.7)
    done(hold)
    assert abs(yaw() - bearing) < .09
    assert max(abs(m.yaw - bearing) for m in references[first_hold:]) < .01

    nav = send(M.NAVIGATE, M.APPROACH, (5.45, -1.05, 1.52), -.71)
    wait(lambda: nav in execution and data["odom"].twist.twist.linear.x > .8, "cruise")
    target, position = execution[nav][0].target, references[-1].position
    bearing = math.atan2(target.y-position.y, target.x-position.x)
    print("goal bearing", bearing, "actual yaw before STOP", yaw())
    assert abs(yaw() - bearing) < .01
    stop = send(M.STOP, M.HOLD, (0., 0., 0.), 0.)
    done(stop)
    assert status[nav].state == MotionStatus.CANCELLED
    brake = execution[stop][0]
    assert brake.motion_kind == M.STOP and not brake.stationary_hold
    duration = sum(brake.trajectory.duration)
    assert (status[stop].header.stamp - brake.trajectory.start_time).to_sec() >= duration
    print("curve brake", duration, "s")

    rotation = send(M.ROTATE, M.ALIGN_AT_END, (0., 0., 0.), 2.)
    wait(lambda: rotation in execution and references[-1].yaw_dot > .6, "turn")
    braking = send(M.STOP, M.HOLD, (0., 0., 0.), 0.)
    done(braking)
    hold = execution[braking][0]
    assert hold.stationary_hold and list(hold.trajectory.duration) == [1., 1.]
    elapsed = (status[braking].header.stamp - hold.trajectory.start_time).to_sec()
    assert elapsed < 2. and status[rotation].state == MotionStatus.CANCELLED
    print("stationary takeover to measured stop", elapsed, "s")

    first_align = len(references)
    initial_yaw = references[-1].yaw
    goal = send(M.NAVIGATE, M.ALIGN_AT_END, (1., -.25, 1.93), -.71)
    done(goal)
    final = execution[goal][-1].trajectory
    end = final.start_time + rospy.Duration(sum(final.duration))
    assert all(abs(m.yaw - initial_yaw) < .001 for m in references[first_align:] if m.header.stamp < end)
    assert abs(yaw() + .71) < .08727
    done(send(M.ROTATE, M.ALIGN_AT_END, (0., 0., 0.), .2))
    assert abs(yaw() - .2) < .08727
    peak = max(abs(m.yaw_dot) for m in references)
    alpha = max(abs(b.yaw_dot-a.yaw_dot)/(b.header.stamp-a.header.stamp).to_sec()
                for a, b in zip(references, references[1:]) if a.header.stamp < b.header.stamp)
    print("peak command rate and acceleration", peak, alpha)
    assert peak <= 1.047198 and alpha <= 2.0945

    # Before the 0.3 m boundary the bearing changes continuously. Inside it the
    # yaw rate should brake to zero and stay there even when the bearing flips.
    tracking = [m for m in curve if -1.5 < m.position.x < -.3]
    error = max(abs(m.yaw - math.atan2(-m.position.y, -m.position.x)) for m in tracking)
    stopped = [m for m in curve if m.position.x > -.15]
    assert error < .02 and stopped[-1].position.x > .2
    assert all(m.yaw_dot == 0. and abs(m.yaw - math.atan(.3/2)) < .02 for m in stopped)
    print("curve peak bearing error", error, "yaw after crossing", stopped[-1].yaw)
    sensor_timer.shutdown()
    for sub in subscriptions:
        sub.unregister()


def main():
    master = Master(port=0)
    master.start()
    os.environ["ROS_MASTER_URI"] = master.uri
    master.handler.setParam("/test", "/use_sim_time", True)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            launch = Path(tmp) / "test.launch"
            launch.write_text(LAUNCH.format(config=ROOT / "simulation/config/adapter.yaml"))
            with (Path(tmp) / "ros.log").open("w+") as log:
                process = subprocess.Popen(["roslaunch", str(launch)], stdout=log, stderr=log)
                try:
                    exercise()
                except Exception:
                    log.seek(0)
                    print("".join(line for line in log if "Raycast time" not in line)[-900:])
                    raise
                finally:
                    import rospy
                    rospy.signal_shutdown("test finished")
                    process.send_signal(signal.SIGINT)
                    process.wait()
    finally:
        master.stop()


if __name__ == "__main__":
    main()

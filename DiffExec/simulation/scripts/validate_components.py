#!/usr/bin/env python3
"""Real ROS/SO3/native-process checks on an owned master, with no Unity or model.

Does not send goals or flight commands. The only physical input is a bounded SO3
external force, always reset to zero. This is component validation, not a Unity
navigation or model acceptance test.
"""
import argparse
from collections import deque
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import threading
import time
import yaml

import rospy
import rosnode
import roslib.packages
from geometry_msgs.msg import Vector3
from mavros_msgs.msg import State
from nav_msgs.msg import Odometry
from std_msgs.msg import Empty

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'simulation/examples'))
from tcp_ports import add_port_arguments, listening


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_port_arguments(parser, master_port=11321, tcp_port=10021)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    for port in [args.master_port, args.tcp_port]:
        if not 1024 <= port <= 65535:
            raise SystemExit('Use unprivileged TCP ports')
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', port))
    stamp = datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d-%H%M%S')
    output = (args.output or Path('/logs/components') / stamp).resolve()
    output.mkdir(parents=True, exist_ok=False)
    report = {'started': stamp, 'scope': 'ROS/native/SO3 only; Unity/model not tested', 'checks': {}}
    config = yaml.safe_load((ROOT/'simulation/config/office.yaml').read_text())
    expected = [float(config['init_'+axis]) for axis in 'xyz']
    processes, handles = [], []
    force = None
    os.environ['ROS_MASTER_URI'] = 'http://127.0.0.1:' + str(args.master_port)
    os.environ['ROS_IP'] = '127.0.0.1'
    os.environ['TCP_PORT'] = str(args.tcp_port)
    os.environ['SCENE'] = 'office'

    def launch(command, name):
        handle = (output / (name + '.log')).open('w')
        handles.append(handle)
        p = subprocess.Popen(command, stdout=handle, stderr=subprocess.STDOUT,
                             start_new_session=True, env=os.environ.copy())
        processes.append(p)
        return p

    def wait_for(predicate, timeout, label):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for p in processes:
                if p.poll() is not None:
                    raise RuntimeError('Launch process exited with code ' + str(p.returncode))
            if predicate():
                return
            time.sleep(0.05)
        raise RuntimeError('Timed out: ' + label)

    try:
        executables = [('diff_planner', 'diff_planner_node'), ('diff_planner', 'traj_server'),
                       ('so3_quadrotor_simulator', 'quadrotor_simulator_so3'),
                       ('diff_exec', 'diff_exec_fsm'),
                       ('diff_exec', 'diff_exec_planner_adapter'),
                       ('diff_exec', 'diff_exec_terminal'),
                       ('diff_exec_unity_bridge', 'monotonic_clock.py'),
                       ('ros_tcp_endpoint', 'default_server_endpoint.py')]
        for package, executable in executables:
            if not roslib.packages.find_node(package, executable):
                raise RuntimeError('Missing executable ' + package + '/' + executable)
        report['checks']['installed_executables'] = True
        launch(['bash', str(ROOT / 'simulation/scripts/run.sh'), 'sim'], 'simulation')
        wait_for(lambda: listening(args.master_port), 30, 'private ROS master')
        wait_for(lambda: listening(args.tcp_port), 20, 'Unity ROS TCP endpoint')
        report['checks']['ros_tcp_endpoint_listening'] = True
        rospy.init_node('diff_exec_component_probe', argv=[sys.argv[0]], disable_signals=True)
        lock = threading.Lock()
        samples = deque(maxlen=10000)
        state = [None]
        heartbeat = [0]
        def odom_callback(msg):
            with lock:
                samples.append((time.monotonic(), msg))
        subscriptions = [
            rospy.Subscriber('/drone_0_visual_slam/odom', Odometry, odom_callback, queue_size=1000),
            rospy.Subscriber('/mavros/state', State, lambda msg: state.__setitem__(0, msg), queue_size=10),
            rospy.Subscriber('/drone_0_traj_server/heartbeat', Empty,
                             lambda _: heartbeat.__setitem__(0, heartbeat[0]+1), queue_size=100)]
        def settled_hover():
            with lock:
                if len(samples) < 100 or heartbeat[0] < 5 or state[0] is None:
                    return False
                now = time.monotonic()
                window = [msg for t, msg in samples if now - t < 1.]
            return len(window) >= 20 and all(
                math.dist([m.pose.pose.position.x, m.pose.pose.position.y, m.pose.pose.position.z], expected) < .1
                and math.hypot(m.twist.twist.linear.x, m.twist.twist.linear.y, m.twist.twist.linear.z) < .15
                for m in window)

        wait_for(settled_hover, 40, 'SO3 odometry, planner heartbeat, flight state and settled hover')
        with lock:
            current = samples[-1][1]
            recent = [msg for t, msg in samples if time.monotonic()-t < 1.0]
        for msg in recent:
            p, q = msg.pose.pose.position, msg.pose.pose.orientation
            values = [p.x,p.y,p.z,q.x,q.y,q.z,q.w]
            if not all(math.isfinite(x) for x in values):
                raise RuntimeError('Nonfinite SO3 state')
            if abs(sum(x*x for x in [q.x,q.y,q.z,q.w])-1.) > .02:
                raise RuntimeError('SO3 quaternion not normalized')
            if msg.header.frame_id != 'world':
                raise RuntimeError('Wrong odometry frame')
        if len(recent) < 20:
            raise RuntimeError('SO3 odometry rate below 20 Hz')
        stamps = [msg.header.stamp.to_sec() for msg in recent]
        if any(b <= a for a, b in zip(stamps, stamps[1:])):
            raise RuntimeError('SO3 odometry timestamps not strictly increasing')
        p = current.pose.pose.position
        report['checks']['so3_hover_measurement'] = {'samples_last_second': len(recent), 'position': [p.x,p.y,p.z]}
        if math.dist([p.x,p.y,p.z],expected) > .2:
            raise RuntimeError('SO3 failed initial hover at '+str(expected)+': '+str([p.x,p.y,p.z]))
        report['checks']['so3_hover'] = True
        if state[0].connected:
            raise RuntimeError('Flight state falsely ready without Unity observations')
        report['checks']['missing_unity_not_ready'] = True

        force = rospy.Publisher('/simulation/disturbance/force', Vector3, queue_size=10)
        wait_for(lambda: force.get_num_connections() > 0, 10, 'SO3 force input')
        baseline = p.x
        end = time.monotonic()+1.
        while time.monotonic() < end:
            force.publish(Vector3(.35,0,0))
            time.sleep(.02)
        force.publish(Vector3())
        with lock:
            displacement = samples[-1][1].pose.pose.position.x-baseline
        if displacement < .002:
            raise RuntimeError('No measured response to bounded external force')
        time.sleep(4.)
        with lock:
            recovered = samples[-1][1].pose.pose.position
        error = math.dist([recovered.x,recovered.y,recovered.z],expected)
        if error > .15:
            raise RuntimeError('SO3 failed to recover from disturbance')
        report['checks']['so3_disturbance_recovery'] = {'displacement_x': displacement, 'recovery_error': error}

        launch(['roslaunch','diff_exec_unity_bridge','exec.launch',
                'config:='+str(ROOT/'simulation/config/exec.yaml'),
                'adapter_config:='+str(ROOT/'simulation/config/adapter.yaml'),
                'model_url:=http://127.0.0.1:1/v1'], 'native')
        def native_ready():
            try:
                names = rosnode.get_node_names()
                return '/diff_exec_fsm' in names and '/diff_exec_planner_adapter' in names
            except Exception:
                return False
        wait_for(native_ready, 20, 'native VLN FSM and adapter startup')
        report['checks']['native_startup_without_device_license'] = True
        terminal = subprocess.run(['rosrun','diff_exec','diff_exec_terminal'],
                                  input='/help\n/quit\n',text=True,capture_output=True,timeout=15)
        (output/'terminal.log').write_text(terminal.stdout+terminal.stderr)
        if terminal.returncode:
            raise RuntimeError('Native terminal failed')
        report['checks']['native_terminal'] = True
        health = subprocess.run(['rosrun','diff_exec_unity_bridge','sensor_health.py','--timeout','2'],
                                text=True,capture_output=True,timeout=10)
        (output/'health-without-unity.log').write_text(health.stdout+health.stderr)
        if health.returncode != 1:
            raise RuntimeError('Missing Unity health check did not return the expected failure')
        report['checks']['health_rejects_missing_unity'] = True
        report['success'] = True
    except Exception as error:
        report['success'], report['error'] = False, str(error)
    finally:
        if force is not None:
            force.publish(Vector3())
            time.sleep(.05)
        for p in reversed(processes):
            if p.poll() is None:
                os.killpg(p.pid, signal.SIGINT)
                try:
                    p.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid, signal.SIGTERM)
                    p.wait(timeout=10)
        for handle in handles:
            handle.close()
        (output/'result.json').write_text(json.dumps(report,indent=2)+'\n')
        print(json.dumps(report,indent=2),flush=True)
        print('Evidence: '+str(output),flush=True)
    return 0 if report['success'] else 1


if __name__ == '__main__':
    raise SystemExit(main())

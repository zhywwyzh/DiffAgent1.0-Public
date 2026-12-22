#!/usr/bin/env python3
"""Fly through the custom house using real Unity observations / Diff-Planner / SO3.

Records actual odometry for a subsequent Unity Collider clearance audit. No model
responses or trajectories are fabricated. Run only when no other task owns flight.
"""
import argparse
import csv
import json
import math
from pathlib import Path
import time
import rospy
from nav_msgs.msg import Odometry
from diff_exec.msg import MotionCommand, MotionStatus


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--route', choices=['rooms', 'detour', 'reading_view', 'reading_center'], default='rooms')
    parser.add_argument('--view-height', type=float, default=1.25)
    args = parser.parse_args(rospy.myargv()[1:])
    if not math.isfinite(args.view_height) or not .8 <= args.view_height <= 2.:
        parser.error('--view-height must be between 0.8 and 2.0 meters')
    args.output.mkdir(parents=True, exist_ok=True)
    rospy.init_node('timber_house_acceptance', anonymous=True)
    if rospy.get_param('/simulation/scene_name', '') != 'timber_house':
        raise SystemExit('This inspected route is only valid in TimberHouse')
    latest, statuses, trace, checks = {}, {}, [], []

    def odom(msg):
        latest['odom'] = msg
        p = msg.pose.pose.position
        trace.append([msg.header.stamp.to_sec(), p.x, p.y, p.z])

    subs = [rospy.Subscriber('/drone_0_visual_slam/odom', Odometry, odom, queue_size=1000),
            rospy.Subscriber('/exec/adapter/status', MotionStatus,
                             lambda m: statuses.__setitem__(m.action_id, m), queue_size=50)]
    pub = rospy.Publisher('/exec/adapter/command', MotionCommand, queue_size=10)

    def wait(predicate, timeout, label):
        end = time.monotonic() + timeout
        while time.monotonic() < end and not rospy.is_shutdown():
            if predicate():
                return
            time.sleep(.02)
        raise RuntimeError('Timed out: ' + label)

    def send(kind, target, heading=0.):
        msg = MotionCommand()
        msg.header.stamp = rospy.Time.now()
        msg.header.frame_id = 'world'
        msg.action_id = msg.header.stamp.to_nsec()
        msg.kind = kind
        msg.target_pose.position.x, msg.target_pose.position.y, msg.target_pose.position.z = target
        msg.target_pose.orientation.z = math.sin(heading/2)
        msg.target_pose.orientation.w = math.cos(heading/2)
        pub.publish(msg)
        return msg.action_id

    def goto(name, target):
        current = latest['odom'].pose.pose.position
        heading = math.atan2(target[1]-current.y, target[0]-current.x)
        started = time.monotonic()
        action = send(MotionCommand.NAVIGATE, target, heading)
        wait(lambda: action in statuses and statuses[action].state != MotionStatus.RUNNING,
             55, name)
        state = statuses[action]
        if state.state != MotionStatus.SUCCEEDED:
            raise RuntimeError(name + ': ' + state.reason)
        p = latest['odom'].pose.pose.position
        actual = [p.x, p.y, p.z]
        error = math.dist(actual, target)
        if error > .3:
            raise RuntimeError(name + ': endpoint error ' + str(error))
        checks.append(dict(name=name, target=target, actual=actual, error=error,
                           elapsed=time.monotonic()-started))
        print(json.dumps(checks[-1]), flush=True)

    routes = {
        'reading_center': [('centered reading viewpoint', [-.05, -.35, args.view_height])],
        'reading_view': [
            ('approach west passage', [-3.65, -2.5, 1.25]),
            ('west passage', [-3.65, .8, 1.25]),
            ('reading room viewpoint', [-.6, .8, 1.25]),
        ],
        'rooms': [
            ('living room to west passage', [-3.65, -2.5, 1.25]),
            ('west passage', [-3.65, .8, 1.25]),
            ('through west reading-room doorway', [-.6, .8, 1.25]),
            ('through east reading-room doorway', [3.65, .8, 1.25]),
            ('east to north corridor', [3.65, 4.1, 1.25]),
            ('north corridor', [0., 4.1, 1.25]),
            ('enter rear storage room', [0., 6., 1.25]),
            ('leave rear storage room', [0., 4.1, 1.25]),
            ('north corridor west', [-3.65, 4.1, 1.25]),
            ('west passage south', [-3.65, -2.5, 1.25]),
            ('return living room', [-6., -4.5, 1.25]),
        ],
        'detour': [
            ('approach west passage', [-3.65, -2.5, 1.25]),
            ('position west of central wall', [-3.65, 2.5, 1.25]),
            ('goal beyond central room; straight line blocked', [3.65, 2.5, 1.25]),
            ('east south passage', [3.65, -2.5, 1.25]),
            ('living room south passage', [-3.65, -2.5, 1.25]),
            ('return living room', [-6., -4.5, 1.25]),
        ],
    }
    report = dict(scope='Real Unity RGB/raycast cloud, Diff-Planner, native adapter and SO3',
                  scene='timber_house', route=args.route, checks=checks)
    try:
        wait(lambda: 'odom' in latest and pub.get_num_connections() > 0, 15, 'adapter')
        for name, target in routes[args.route]:
            goto(name, target)
        heading = math.pi/2 if args.route.startswith('reading_') else 0.
        action = send(MotionCommand.ROTATE, routes[args.route][-1][1], heading)
        wait(lambda: action in statuses and statuses[action].state != MotionStatus.RUNNING, 25, 'restore initial heading')
        if statuses[action].state != MotionStatus.SUCCEEDED:
            raise RuntimeError(statuses[action].reason)
        report['success'] = True
    except Exception as error:
        report.update(success=False, error=str(error))
        if 'odom' in latest:
            p = latest['odom'].pose.pose.position
            send(MotionCommand.STOP, [p.x, p.y, p.z])
            time.sleep(1)
    with (args.output/'odometry.csv').open('w') as f:
        writer = csv.writer(f)
        writer.writerow(['stamp', 'x', 'y', 'z'])
        writer.writerows(trace)
    (args.output/'result.json').write_text(json.dumps(report, indent=2)+'\n')
    print(json.dumps(report, indent=2))
    return 0 if report['success'] else 1


if __name__ == '__main__':
    raise SystemExit(main())

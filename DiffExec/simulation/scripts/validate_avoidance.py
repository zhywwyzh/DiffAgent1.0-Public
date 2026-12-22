#!/usr/bin/env python3
"""Neighborhood: cross the inspected tree's direct line and measure the detour.

The tree collider was inspected in the actual scene: ROS XY center (0.05,5.13),
approximately 0.35 x 0.35 m. This checks geometry clearance, not contact dynamics.
"""
import argparse
import csv
import json
import math
from pathlib import Path
import time
import rospy
from nav_msgs.msg import Odometry
from diff_exec.msg import MotionCommand,MotionStatus


def main():
    parser=argparse.ArgumentParser(description=__doc__); parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(rospy.myargv()[1:]); args.output.mkdir(parents=True,exist_ok=True)
    rospy.init_node('diff_exec_mesh_avoidance_acceptance',anonymous=True)
    if rospy.get_param('/simulation/scene_name','') != 'neighborhood':
        raise SystemExit('This inspected tree route is only valid in Neighborhood')
    latest={}; statuses={}; samples=[]; recording=[False]
    def odom(msg):
        latest['odom']=msg
        if recording[0]:
            p=msg.pose.pose.position; samples.append([msg.header.stamp.to_sec(),p.x,p.y,p.z])
    subs=[rospy.Subscriber('/drone_0_visual_slam/odom',Odometry,odom,queue_size=1000),
          rospy.Subscriber('/exec/adapter/status',MotionStatus,lambda m:statuses.__setitem__(m.action_id,m),queue_size=30)]
    pub=rospy.Publisher('/exec/adapter/command',MotionCommand,queue_size=10)
    def wait(predicate,timeout):
        end=time.monotonic()+timeout
        while time.monotonic()<end:
            if predicate(): return
            time.sleep(.02)
        raise RuntimeError('Timed out waiting for real trajectory completion')
    def send(kind,target):
        msg=MotionCommand(); msg.header.stamp=rospy.Time.now(); msg.header.frame_id='world'; msg.action_id=msg.header.stamp.to_nsec(); msg.kind=kind
        msg.target_pose.position.x,msg.target_pose.position.y,msg.target_pose.position.z=target
        msg.target_pose.orientation.z=math.sin(math.pi/4); msg.target_pose.orientation.w=math.cos(math.pi/4)
        pub.publish(msg); return msg.action_id
    def goto(target):
        action=send(MotionCommand.NAVIGATE,target)
        wait(lambda:action in statuses and statuses[action].state!=MotionStatus.RUNNING,45)
        if statuses[action].state!=MotionStatus.SUCCEEDED: raise RuntimeError(statuses[action].reason)
    report={'scope':'Actual tree collider / Diff-Planner / SO3 geometry clearance','obstacle_center':[.05,5.13],'obstacle_half_size':[.175,.175]}
    try:
        wait(lambda:'odom' in latest and pub.get_num_connections()>0,10)
        goto([0,2,1]); recording[0]=True; goto([0,6.8,1]); recording[0]=False
        clearance=[math.hypot(max(abs(x-.05)-.175,0),max(abs(y-5.13)-.175,0)) for _,x,y,z in samples]
        near=[abs(x) for _,x,y,z in samples if abs(y-5.13)<.5]
        endpoint=samples[-1][1:]
        report.update(min_tree_aabb_clearance=min(clearance),lateral_detour=max(near) if near else 0,samples=len(samples),endpoint=endpoint)
        if math.dist(endpoint,[0,6.8,1])>.3: raise RuntimeError('Did not reach the goal beyond the tree')
        if not near or min(clearance)<.18: raise RuntimeError('Insufficient clearance from the inspected tree collider')
        if max(near)<.2: raise RuntimeError('No measured detour around the blocked direct line')
        goto([0,2,1]); goto([0,0,1]); report['success']=True
    except Exception as error:
        report.update(success=False,error=str(error))
        if 'odom' in latest:
            p=latest['odom'].pose.pose.position; send(MotionCommand.STOP,[p.x,p.y,p.z]); time.sleep(1)
    with (args.output/'odometry.csv').open('w') as output:
        writer=csv.writer(output); writer.writerow(['stamp','x','y','z']); writer.writerows(samples)
    (args.output/'result.json').write_text(json.dumps(report,indent=2)+'\n'); print(json.dumps(report,indent=2))
    return 0 if report['success'] else 1


if __name__=='__main__': raise SystemExit(main())

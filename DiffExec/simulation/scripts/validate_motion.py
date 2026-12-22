#!/usr/bin/env python3
"""Exercise actual adapter/planner/SO3/Unity motion, without model inference."""
import argparse
import csv
import json
import math
from pathlib import Path
import time
import rospy
from nav_msgs.msg import Odometry
from mavros_msgs.msg import State
from diff_exec.msg import MotionCommand, MotionStatus


def yaw(msg):
    q=msg.pose.pose.orientation
    return math.atan2(2*(q.w*q.z+q.x*q.y),1-2*(q.y*q.y+q.z*q.z))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(rospy.myargv()[1:]); args.output.mkdir(parents=True,exist_ok=True)
    rospy.init_node('diff_exec_motion_acceptance',anonymous=True)
    latest={}; statuses={}; trace=[]; checks=[]
    def odom(msg):
        latest['odom']=msg
        p=msg.pose.pose.position; v=msg.twist.twist.linear
        trace.append([msg.header.stamp.to_sec(),p.x,p.y,p.z,yaw(msg),v.x,v.y,v.z])
    subs=[rospy.Subscriber('/drone_0_visual_slam/odom',Odometry,odom,queue_size=1000),
          rospy.Subscriber('/mavros/state',State,lambda m:latest.__setitem__('state',m),queue_size=5),
          rospy.Subscriber('/exec/adapter/status',MotionStatus,lambda m:statuses.__setitem__(m.action_id,m),queue_size=100)]
    pub=rospy.Publisher('/exec/adapter/command',MotionCommand,queue_size=10)
    def wait(predicate,seconds,label):
        end=time.monotonic()+seconds
        while time.monotonic()<end:
            if predicate(): return
            time.sleep(.02)
        raise RuntimeError('Timed out: '+label)
    def send(kind,target=None,heading=None,policy=MotionCommand.HOLD):
        m=MotionCommand(); m.header.stamp=rospy.Time.now(); m.header.frame_id='world'
        m.action_id=m.header.stamp.to_nsec(); m.kind=kind
        m.yaw_policy=MotionCommand.ALIGN_AT_END if kind==MotionCommand.ROTATE else policy
        current=latest['odom']; p=current.pose.pose.position
        position=target or [p.x,p.y,p.z]
        m.target_pose.position.x,m.target_pose.position.y,m.target_pose.position.z=position
        angle=yaw(current) if heading is None else heading
        m.target_pose.orientation.z=math.sin(angle/2); m.target_pose.orientation.w=math.cos(angle/2)
        pub.publish(m); return m.action_id
    def done(action,timeout=30):
        wait(lambda:action in statuses and statuses[action].state!=MotionStatus.RUNNING,timeout,'motion completion')
        status=statuses[action]
        if status.state!=MotionStatus.SUCCEEDED: raise RuntimeError(status.reason)
        return status
    def pose():
        m=latest['odom']; p=m.pose.pose.position
        return [p.x,p.y,p.z,yaw(m)]
    report={'scope':'Real Unity/adapter/planner/SO3 motion; no model','checks':checks}
    try:
        wait(lambda:'odom' in latest and 'state' in latest and latest['state'].connected and pub.get_num_connections()>0,15,'healthy Unity and adapter')
        origin=pose(); report['start']=origin
        target=[origin[0]+.5,origin[1],origin[2]]
        done(send(MotionCommand.NAVIGATE,target,origin[3]))
        measured=pose(); error=math.dist(target,measured[:3])
        if error>.3: raise RuntimeError('Translation endpoint outside tolerance')
        checks.append({'test':'translate_0.5m','target':target,'measured':measured,'error':error})
        desired=origin[3]+math.pi/6
        done(send(MotionCommand.ROTATE,heading=desired))
        measured=pose(); angle=abs(math.atan2(math.sin(measured[3]-desired),math.cos(measured[3]-desired)))
        if angle>math.radians(5): raise RuntimeError('Rotation endpoint outside tolerance')
        checks.append({'test':'rotate_30deg','measured':measured,'yaw_error_rad':angle})
        done(send(MotionCommand.ROTATE,heading=origin[3]))
        start=pose(); nav=send(MotionCommand.NAVIGATE,[start[0]+1.5,start[1],start[2]],origin[3])
        wait(lambda:abs(pose()[0]-start[0])>.12,20,'measured motion before STOP')
        stopped_at=pose(); done(send(MotionCommand.STOP),12); time.sleep(1)
        end=pose(); v=latest['odom'].twist.twist.linear; speed=math.sqrt(v.x*v.x+v.y*v.y+v.z*v.z)
        if speed>.15: raise RuntimeError('STOP failed measured settling')
        checks.append({'test':'stop_active_trajectory','issued_at':stopped_at,'settled_at':end,'speed':speed,
                       'cancelled_navigation':nav in statuses and statuses[nav].state==MotionStatus.CANCELLED})
        done(send(MotionCommand.NAVIGATE,origin[:3],origin[3],MotionCommand.ALIGN_AT_END))
        checks.append({'test':'return_to_start','measured':pose()})
        report['success']=True
    except Exception as error:
        report.update(success=False,error=str(error))
        if pub.get_num_connections()>0 and 'odom' in latest:
            send(MotionCommand.STOP); time.sleep(1)
    with (args.output/'odometry.csv').open('w') as out:
        writer=csv.writer(out); writer.writerow(['stamp','x','y','z','yaw','vx','vy','vz']); writer.writerows(trace)
    (args.output/'result.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2)); return 0 if report['success'] else 1


if __name__=='__main__': raise SystemExit(main())

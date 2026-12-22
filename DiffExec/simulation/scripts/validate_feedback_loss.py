#!/usr/bin/env python3
"""Drop real Unity observations during motion; verify hold and explicit recovery."""
import argparse
import json
import math
from pathlib import Path
import time
import uuid
import rospy
from mavros_msgs.msg import State
from nav_msgs.msg import Odometry
from sensor_msgs.msg import PointCloud2
from quadrotor_msgs.msg import PositionCommand
from std_srvs.srv import Trigger
from diff_exec.msg import MotionCommand, MotionStatus


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--commands',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(rospy.myargv()[1:]); args.output.mkdir(parents=True,exist_ok=True)
    rospy.init_node('diff_exec_feedback_loss_acceptance',anonymous=True)
    data={}; statuses={}; last_command=[0.]
    def receive(key,msg): data[key]=msg
    subs=[rospy.Subscriber('/drone_0_visual_slam/odom',Odometry,lambda m:receive('odom',m),queue_size=20),
          rospy.Subscriber('/mavros/state',State,lambda m:receive('state',m),queue_size=10),
          rospy.Subscriber('/simulation/cloud',PointCloud2,lambda m:receive('cloud',m),queue_size=5),
          rospy.Subscriber('/drone_0_planning/pos_cmd',PositionCommand,lambda m:last_command.__setitem__(0,time.monotonic()),queue_size=5),
          rospy.Subscriber('/exec/adapter/status',MotionStatus,lambda m:statuses.__setitem__(m.action_id,m),queue_size=30)]
    publisher=rospy.Publisher('/exec/adapter/command',MotionCommand,queue_size=10)
    reset=rospy.ServiceProxy('/simulation/reset_fault',Trigger)
    def wait(predicate,seconds,label):
        end=time.monotonic()+seconds
        while time.monotonic()<end:
            if predicate(): return
            time.sleep(.02)
        raise RuntimeError('Timed out: '+label)
    def editor(action):
        tmp=args.commands.with_suffix('.tmp')
        tmp.write_text(json.dumps({'id':str(uuid.uuid4()),'action':action})); tmp.replace(args.commands)
    def position():
        p=data['odom'].pose.pose.position
        return [p.x,p.y,p.z]
    def send(kind,target=None):
        msg=MotionCommand(); msg.header.stamp=rospy.Time.now(); msg.header.frame_id='world'
        msg.action_id=msg.header.stamp.to_nsec(); msg.kind=kind
        p=target or position(); msg.target_pose.position.x,msg.target_pose.position.y,msg.target_pose.position.z=p
        q=data['odom'].pose.pose.orientation; msg.target_pose.orientation=q
        publisher.publish(msg); return msg.action_id
    report={'scope':'Actual Unity observations disabled during real motion'}
    try:
        wait(lambda:'odom' in data and 'state' in data and data['state'].connected and publisher.get_num_connections()>0,15,'ready')
        origin=position(); target=[origin[0]+1.,origin[1],origin[2]]; send(MotionCommand.NAVIGATE,target)
        wait(lambda:math.dist(position(),origin)>.08,15,'measured motion')
        editor('sensors_off')
        wait(lambda:not data['state'].connected,3,'latched feedback fault')
        held=position(); samples=[]; end=time.monotonic()+3.
        while time.monotonic()<end:
            samples.append(math.dist(position(),held)); time.sleep(.02)
        v=data['odom'].twist.twist.linear
        speed=math.sqrt(v.x*v.x+v.y*v.y+v.z*v.z)
        report.update(held_at=held,hold_peak_displacement=max(samples),hold_settled_error=samples[-1],hold_settled_speed=speed)
        if max(samples)>.5 or samples[-1]>.15 or speed>.15:
            raise RuntimeError('Feedback loss did not converge to the held position')
        editor('sensors_on')
        wait(lambda:'cloud' in data and 0<=rospy.get_time()-data['cloud'].header.stamp.to_sec()<.3,8,'actual observations restored')
        time.sleep(.3)
        if data['state'].connected: raise RuntimeError('Fault automatically cleared')
        busy=time.monotonic()-last_command[0]<.5
        if busy:
            response=reset()
            report['reset_while_old_stream']={'stream_busy':True,'success':response.success,'message':response.message}
            if response.success: raise RuntimeError('Reset admitted an old planner command stream')
        else:
            report['reset_while_old_stream']={'stream_busy':False,'attempted':False}
        stop=send(MotionCommand.STOP)
        wait(lambda:stop in statuses and statuses[stop].state!=MotionStatus.RUNNING,12,'explicit STOP')
        if statuses[stop].state!=MotionStatus.SUCCEEDED: raise RuntimeError(statuses[stop].reason)
        wait(lambda:time.monotonic()-last_command[0]>.6,15,'old planner stream idle')
        response=reset()
        if not response.success: raise RuntimeError(response.message)
        anchor=position(); time.sleep(1.5); report['post_reset_drift']=math.dist(position(),anchor)
        if report['post_reset_drift']>.1: raise RuntimeError('Old motion replayed after reset')
        report['success']=True
    except Exception as error:
        report.update(success=False,error=str(error))
        if 'odom' in data and publisher.get_num_connections()>0: send(MotionCommand.STOP)
    finally:
        editor('sensors_on')
    (args.output/'result.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2)); return 0 if report['success'] else 1


if __name__=='__main__': raise SystemExit(main())

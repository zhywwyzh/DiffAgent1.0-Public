#!/usr/bin/env python3
"""One real ROS episode. Used by the host runner via docker exec/stdin."""
import argparse
import csv
import json
import math
import os
from pathlib import Path
import time
import rospy
from nav_msgs.msg import Odometry
from sensor_msgs.msg import CompressedImage
from mavros_msgs.msg import State
from std_msgs.msg import String
from std_srvs.srv import Trigger
from quadrotor_msgs.msg import ExecRequest,ExecResult,PositionCommand
from diff_exec.msg import MotionCommand,MotionStatus


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(rospy.myargv()[1:]);args.output.mkdir(parents=True,exist_ok=False)
    case=json.loads(os.environ['EXAMPLE_JSON']);rospy.init_node('diff_exec_example_episode',anonymous=True)
    latest={};rows=[];events=[];targets=[];statuses={};run={'active':False,'final':None,'chat_id':None}
    report={'case_id':case['id'],'request_completed':False,'startup_reset':False,'task_submitted':False,'steps':[]}
    def odom(m):
        latest['odom']=m;p=m.pose.pose.position;q=m.pose.pose.orientation
        rows.append([m.header.stamp.to_sec(),p.x,p.y,p.z,q.x,q.y,q.z,q.w])
    def outcome(m):
        latest['outcome']=m.data
        events.append({'topic':'outcome','time':time.monotonic(),'text':m.data})
        if m.data=='running':run['active']=True
        elif run['active'] and m.data!='idle':run['final']=m.data
    def chat(m):
        p=m.data.split('\t',2)
        if len(p)==3 and p[0]==run['chat_id'] and p[1] in ('ok','error'):
            run['final']=p[2];run['chat_ok']=p[1]=='ok'
    def grounded(m):
        o=m.object_pose.position;t=m.target_pose.position
        targets.append({'visible':m.visible,'object':[o.x,o.y,o.z],'target':[t.x,t.y,t.z]})
    subs=[rospy.Subscriber('/drone_0_visual_slam/odom',Odometry,odom,queue_size=1000),
          rospy.Subscriber('/mavros/state',State,lambda m:latest.__setitem__('state',m),queue_size=10),
          rospy.Subscriber('/simulation/rgb/compressed',CompressedImage,lambda m:latest.__setitem__('rgb',m),queue_size=2),
          rospy.Subscriber('/monitor/task_outcome',String,outcome,queue_size=100),
          rospy.Subscriber('/exec/chat/response',String,chat,queue_size=10),
          rospy.Subscriber('/exec/output/result',ExecResult,grounded,queue_size=20),
          rospy.Subscriber('/exec/adapter/status',MotionStatus,lambda m:statuses.__setitem__(m.action_id,m),queue_size=100),
          rospy.Subscriber('/drone_0_planning/pos_cmd',PositionCommand,lambda m:latest.__setitem__('planner_command_at',time.monotonic()),queue_size=10)]
    task=rospy.Publisher('/exec/input/request',ExecRequest,queue_size=10)
    conversation=rospy.Publisher('/exec/chat/request',String,queue_size=5)
    preparation=rospy.Publisher('/exec/adapter/command',MotionCommand,queue_size=2)
    def wait(predicate,seconds,label):
        deadline=time.monotonic()+seconds
        while not rospy.is_shutdown() and time.monotonic()<deadline:
            if predicate():return
            time.sleep(.02)
        raise RuntimeError('Timed out: '+label)
    def yaw():
        q=latest['odom'].pose.pose.orientation
        return math.degrees(math.atan2(2*(q.w*q.z+q.x*q.y),1-2*(q.y*q.y+q.z*q.z)))
    def position():
        p=latest['odom'].pose.pose.position;return [p.x,p.y,p.z]
    def yaw_error():return abs((yaw()-case['start']['yaw_deg']+180)%360-180)
    def stop():
        m=ExecRequest();m.header.stamp=rospy.Time.now();m.prompt='stop';task.publish(m)
    started=time.monotonic()
    try:
        wait(lambda:all(k in latest for k in ('odom','state','rgb')) and task.get_num_connections()>0 and conversation.get_num_connections()>0,15,'native VLN FSM and sensors')
        # Initialization intentionally issues a native STOP before warmup.
        # Confirm a linked operator STOP before preparing the episode pose.
        stop()
        wait(lambda:latest.get('outcome','').startswith('[已停止]'),15,'initial STOP confirmation')
        wait(lambda:time.monotonic()-latest.get('planner_command_at',0)>.6,10,'old planner stream idle')
        report['initial_stop_confirmed']=True
        if not latest['state'].connected:
            reset=rospy.ServiceProxy('/simulation/reset_fault',Trigger)()
            report['startup_reset']={'success':reset.success,'message':reset.message}
            if not reset.success:raise RuntimeError('startup_feedback_unavailable: '+reset.message)
        wait(lambda:latest['state'].connected,5,'connected flight state')
        if yaw_error()>1.5:
            m=MotionCommand();m.header.stamp=rospy.Time.now();m.header.frame_id='world';m.action_id=m.header.stamp.to_nsec();m.kind=MotionCommand.ROTATE
            m.target_pose.position=latest['odom'].pose.pose.position
            a=math.radians(case['start']['yaw_deg']);m.target_pose.orientation.z=math.sin(a/2);m.target_pose.orientation.w=math.cos(a/2)
            preparation.publish(m)
            wait(lambda:m.action_id in statuses and statuses[m.action_id].state!=MotionStatus.RUNNING,25,'prepare starting heading')
            if statuses[m.action_id].state!=MotionStatus.SUCCEEDED:raise RuntimeError('starting_heading_failed: '+statuses[m.action_id].reason)
        target=[case['start']['position'][k] for k in ('x','y','z')]
        wait(lambda:math.dist(position(),target)<.1 and yaw_error()<2,10,'specified initial pose')
        time.sleep(.8)
        if not latest['state'].connected:raise RuntimeError('feedback_lost_before_request')
        (args.output/'start.jpg').write_bytes(latest['rgb'].data)
        rows.clear();events.clear();targets.clear();time.sleep(.05)
        for step in case['steps']:
            report['task_submitted']=True
            # Native chat protocol accepts a decimal request ID (at most 32 digits).
            run.update(active=False,final=None,chat_ok=False,chat_id=str(time.monotonic_ns()))
            if step['channel']=='chat':conversation.publish(String(data=run['chat_id']+'\t'+step['instruction']))
            else:
                m=ExecRequest();m.header.stamp=rospy.Time.now();m.prompt=step['instruction'];task.publish(m)
            wait(lambda:run['final'] is not None,case.get('timeout_s',60),'task response/completion')
            ok=run['chat_ok'] if step['channel']=='chat' else run['final'].startswith('[已完成]')
            report['steps'].append({'instruction':step['instruction'],'channel':step['channel'],'completed':ok,'response':run['final']})
            if step['channel']=='chat':report['answer']=run['final']
            if not ok:raise RuntimeError('request_failed: '+run['final'])
        report['request_completed']=True
        time.sleep(1.)
    except Exception as error:
        report['error']=str(error)
        try:stop();time.sleep(1.)
        except Exception:pass
    finally:
        report.update(elapsed_s=time.monotonic()-started,events=events,targets=targets)
        with (args.output/'odometry.csv').open('w') as f:
            w=csv.writer(f);w.writerow(['stamp','x','y','z','qx','qy','qz','qw']);w.writerows(rows)
        (args.output/'episode.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
        print(json.dumps(report,ensure_ascii=False,indent=2))
    return 0 if report['request_completed'] else 1


if __name__=='__main__':raise SystemExit(main())

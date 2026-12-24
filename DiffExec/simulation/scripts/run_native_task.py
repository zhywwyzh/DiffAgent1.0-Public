#!/usr/bin/env python3
"""Submit one real native task/chat request and record its reported outcome."""
import argparse
import csv
import json
import os
from pathlib import Path
import time
import rospy
from nav_msgs.msg import Odometry
from std_msgs.msg import String
from quadrotor_msgs.msg import ExecRequest, ExecResult


def task_payload(prompt, request_id):
    """Build an operator control or forward an explicit v1 task."""
    schema = "diff_exec.tool_call/v1"
    controls = {
        "/stop": "emergency-stop", "stop": "emergency-stop", "emergency-stop": "emergency-stop",
        "takeoff": "takeoff", "land": "landing", "landing": "landing",
    }
    control = controls.get(prompt.strip().lower())
    if control:
        return {"schema": schema, "id": request_id, "control": control}
    call = json.loads(prompt)
    if not isinstance(call, dict) or call.get("schema") != schema:
        raise ValueError("expected diff_exec.tool_call/v1 JSON or takeoff, landing, stop")
    call.setdefault("id", request_id)
    return call


def task_message(payload):
    message = ExecRequest()
    message.header.stamp = rospy.Time.now()
    message.prompt = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return message


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('prompt', help='diff_exec.tool_call/v1 JSON, takeoff, landing, stop, or a --chat question')
    parser.add_argument('--chat',action='store_true')
    parser.add_argument('--require-visible-target',action='store_true',help='Require actual object grounding, not just a completed motion')
    parser.add_argument('--timeout',type=float,default=90)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(rospy.myargv()[1:])
    event_topic = os.environ.get('COPAW_EXEC_TASK_EVENT_TOPIC', '/monitor/task_event')
    if not event_topic:
        parser.error('COPAW_EXEC_TASK_EVENT_TOPIC must not be empty')
    args.output.mkdir(parents=True,exist_ok=True)
    request_id = str(time.time_ns())
    if not args.chat:
        try:
            payload = task_payload(args.prompt, request_id)
        except ValueError as exc:
            parser.error(f"Invalid diff_exec.tool_call/v1 request: {exc}")
        request_id = payload["id"].strip(" \t\r\n\f\v")
    rospy.init_node('diff_exec_native_task_probe',anonymous=True)
    events=[]; trace=[]; targets=[]; state={'final':None}
    def target(m):
        obj=m.object_pose.position; goal=m.target_pose.position
        targets.append({'visible':m.visible,'object':[obj.x,obj.y,obj.z],'target':[goal.x,goal.y,goal.z]})
    def odom(m):
        p=m.pose.pose.position; q=m.pose.pose.orientation
        trace.append([m.header.stamp.to_sec(),p.x,p.y,p.z,q.x,q.y,q.z,q.w])
    def task_event(m):
        event = json.loads(m.data)
        if event.get('schema') != 'diff_exec.task_event/v1' or event.get('request_id') != request_id:
            return
        events.append({'at':time.time(),'topic':'task_event',**event})
        if event['status'] in ('done', 'fail'):
            state['task_ok'] = event['status'] == 'done'
            state['final'] = event['outcome']
    def chat(m):
        parts=m.data.split('\t',2)
        if len(parts)==3 and parts[0]==request_id:
            events.append({'at':time.time(),'topic':'chat','phase':parts[1],'text':parts[2]})
            if parts[1] in ['ok','error']: state['final']=parts[2]; state['chat_ok']=parts[1]=='ok'
    if args.chat:
        subs = [rospy.Subscriber('/exec/chat/response', String, chat, queue_size=100)]
    else:
        subs = [
            rospy.Subscriber('/exec/output/result', ExecResult, target, queue_size=20),
            rospy.Subscriber('/drone_0_visual_slam/odom', Odometry, odom, queue_size=1000),
            rospy.Subscriber(event_topic, String, task_event, queue_size=100),
            rospy.Subscriber('/monitor/navigation_progress', String, lambda m:events.append({'at':time.time(),'topic':'progress','text':m.data}), queue_size=100),
        ]
    pub=rospy.Publisher('/exec/chat/request' if args.chat else '/exec/input/request',String if args.chat else ExecRequest,queue_size=10)
    deadline=time.monotonic()+10
    while pub.get_num_connections()==0 and time.monotonic()<deadline: time.sleep(.05)
    if not pub.get_num_connections(): raise RuntimeError('Native VLN FSM not connected')
    time.sleep(.5)
    state.update(final=None); events.clear(); trace.clear(); targets.clear()
    if args.chat: message=String(data=request_id+'\t'+args.prompt)
    else:
        message = task_message(payload)
    started=time.monotonic(); pub.publish(message)
    while state['final'] is None and time.monotonic()-started<args.timeout: time.sleep(.05)
    success=state.get('chat_ok' if args.chat else 'task_ok', False)
    if args.require_visible_target:
        success=success and any(item['visible'] for item in targets)
    result={'prompt':args.prompt,'request_id':request_id,'chat':args.chat,'elapsed':time.monotonic()-started,'success':success,
            'final':state['final'],'events':events,'targets':targets,'start':trace[0] if trace else None,'end':trace[-1] if trace else None}
    if state['final'] is None:
        result['error']='Timed out; requested explicit STOP'
        stop=rospy.Publisher('/exec/input/request',ExecRequest,queue_size=2); time.sleep(.3)
        stop.publish(task_message(task_payload('stop', str(time.time_ns()))))
        time.sleep(1)
    with (args.output/'odometry.csv').open('w') as output:
        writer=csv.writer(output); writer.writerow(['stamp','x','y','z','qx','qy','qz','qw']); writer.writerows(trace)
    (args.output/'result.json').write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
    print(json.dumps(result,indent=2,ensure_ascii=False)); return 0 if success else 1


if __name__=='__main__': raise SystemExit(main())

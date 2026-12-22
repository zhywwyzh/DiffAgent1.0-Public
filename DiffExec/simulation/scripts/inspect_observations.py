#!/usr/bin/env python3
"""Record actual Unity ROS observations, rates and range/frame checks."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import threading
import time
import cv2
import numpy as np
import rospy
import rosgraph
from nav_msgs.msg import Odometry
from sensor_msgs.msg import CompressedImage, PointCloud2, Image
from std_msgs.msg import String


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--seconds', type=float, default=8.)
    args = parser.parse_args(rospy.myargv()[1:])
    args.output.mkdir(parents=True, exist_ok=True)
    rospy.init_node('diff_exec_observation_inspection', anonymous=True)
    profile = rospy.get_param('/simulation/sensor_profile','baseline')
    latest, counts = {}, defaultdict(int)
    pairs = {}
    ages = []
    lock = threading.Lock()
    def receive(key, msg):
        latest[key] = msg
        counts[key] += 1
        if key in ('rgb','raw','cloud','pose'):
            stamp = msg.header.stamp.to_nsec()
            with lock:
                group = pairs.setdefault(stamp,{})
                group[key] = msg
                if len(group) == (3 if profile=='baseline' else 4):
                    latest['pair'] = group.copy()
                    ages.append(rospy.get_time() - msg.header.stamp.to_sec())
                if len(pairs)>6:
                    del pairs[min(pairs)]
    specs = [
        ('rgb','/simulation/rgb/compressed',CompressedImage),
        ('cloud','/simulation/cloud',PointCloud2),
        ('pose','/simulation/observation_odom',Odometry),
        ('dynamics','/drone_0_visual_slam/odom',Odometry),
        ('map','/drone_0_diff_planner_node/grid_map/occupancy_inflate',PointCloud2),
        ('scene','/simulation/scene',String)]
    if profile != 'baseline':
        specs.append(('raw','/simulation/rgb/raw',Image))
    subscribers = [rospy.Subscriber(topic, kind, lambda msg,k=key:receive(k,msg),queue_size=2,
                                      buff_size=2**23, tcp_nodelay=True)
                   for key,topic,kind in specs]
    start = time.monotonic()
    while time.monotonic()-start < args.seconds:
        time.sleep(.02)
    # Freeze the timestamps before JPEG decoding, compression and filesystem I/O.
    with lock:
        observed = rospy.get_time()
        pair = latest.get('pair')
        ages_at_capture = list(ages)
    elapsed = time.monotonic()-start
    report = {'profile':profile,'seed':rospy.get_param('/simulation/sensor_seed',42),'seconds':elapsed,'counts':dict(counts),'rates':{k:v/elapsed for k,v in counts.items()}}
    if pair is None or any(key not in latest for key,_,_ in specs):
        report.update(success=False,error='Missing actual Unity topics')
    else:
        report.update(matched=len(ages_at_capture),
                      pair_age_median_s=float(np.median(ages_at_capture)),
                      pair_age_p95_s=float(np.percentile(ages_at_capture,95)))
        rgb, cloud, pose = [pair[key] for key in ['rgb','cloud','pose']]
        args.output.joinpath('rgb.jpg').write_bytes(bytes(rgb.data))
        image=cv2.imdecode(np.frombuffer(rgb.data,np.uint8),cv2.IMREAD_COLOR)
        if cloud.point_step != 12:
            raise RuntimeError('Expected float32 xyz point_step=12')
        points=np.frombuffer(cloud.data,dtype='<f4').reshape(-1,3)
        p=pose.pose.pose.position
        center=np.array([p.x,p.y,p.z])
        distance=np.linalg.norm(points-center,axis=1)
        np.savez_compressed(str(args.output/'cloud.npz'),points=points,position=center)
        stamps=[msg.header.stamp.to_sec() for msg in [rgb,cloud,pose]]
        report.update(scene=latest['scene'].data,image_shape=list(image.shape) if image is not None else None,
                      image_std=float(image.std()) if image is not None else 0,
                      points=len(points),cloud_frame=cloud.header.frame_id,position=center.tolist(),
                      range_min=float(distance.min()) if len(points) else None,
                      range_max=float(distance.max()) if len(points) else None,
                      stamp_spread=max(stamps)-min(stamps),age=observed-min(stamps))
        report['map_points']=latest['map'].width
        report['planner_cloud_link']='/drone_0_diff_planner_node' in dict(rosgraph.Master(rospy.get_name()).getSystemState()[1]).get('/simulation/cloud',[])
        report['success']=(image is not None and image.shape == (480,640,3) and image.std()>5
                           and len(points)>0 and np.isfinite(points).all() and cloud.header.frame_id=='world'
                           and distance.min()>.5 and distance.max()<float(rospy.get_param('/simulation/cloud_range',5.0))+.15
                           and report['stamp_spread']==0 and -.05<=report['age']<.5
                           and report['pair_age_p95_s']<.5
                           and report['rates'].get('rgb',0)>2)
        report['success']=bool(report['success'] and report['planner_cloud_link'] and report['map_points']>0)
        if profile != 'baseline' and image is not None:
            raw = pair['raw']
            target = np.frombuffer(raw.data,np.uint8).reshape(480,640,3)[:,:,::-1]
            cv2.imwrite(str(args.output/'raw.png'),target)
            error = float(cv2.norm(target,image,cv2.NORM_L1)/target.size)
            report['raw_jpeg_mae'] = error
            report['success'] = report['success'] and error<10 and raw.encoding=='rgb8'
    (args.output/'result.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))
    return 0 if report['success'] else 1


if __name__=='__main__':
    raise SystemExit(main())

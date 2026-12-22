#!/usr/bin/env python3
"""Require actual fresh, paired Unity observations, not merely a TCP connection."""
import argparse
import os
import threading
import time
import rospy
import rosgraph
from nav_msgs.msg import Odometry
from mavros_msgs.msg import State
from sensor_msgs.msg import CompressedImage, PointCloud2
from std_msgs.msg import Empty, String


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--timeout", type=float, default=60)
    parser.add_argument("--flight-ready", action="store_true", help="Also require settled, connected flight state")
    args = parser.parse_args(rospy.myargv()[1:])
    rospy.init_node("unity_sensor_health", anonymous=True)
    expected_scene = rospy.get_param("/simulation/scene_name", "")
    samples = {}
    lock = threading.Lock()
    paired = {}
    def callback(key, msg):
        now = time.monotonic()
        samples[key] = (now, msg)
        if profile != 'baseline' and key in ('raw','cloud','observation','rgb'):
            # Record exact matches even when the next scan is already arriving.
            stamp = msg.header.stamp.to_nsec()
            with lock:
                group = paired.setdefault(stamp,set())
                group.add(key)
                if len(group) == 4:
                    samples['paired'] = (now,stamp)
                if len(paired)>12:
                    del paired[min(paired)]
    specs = [("rgb", "/simulation/rgb/compressed", CompressedImage),
             ("cloud", "/simulation/cloud", PointCloud2),
             ("observation", "/simulation/observation_odom", Odometry),
             ("dynamics", "/drone_0_visual_slam/odom", Odometry),
             ("planner", "/drone_0_traj_server/heartbeat", Empty),
             ("map", "/drone_0_diff_planner_node/grid_map/occupancy_inflate", PointCloud2),
             ("scene", "/simulation/scene", String)]
    profile = os.environ.get('SIM_PROFILE','baseline')
    if profile != 'baseline':
        from sensor_msgs.msg import Image
        expected = profile + ':' + os.environ.get('SIM_SEED','42')
        specs.extend([('raw','/simulation/rgb/raw',Image),
                      ('profile','/simulation/sensor_profile',String)])
    if args.flight_ready:
        specs.append(("flight", "/mavros/state", State))
    subs = [rospy.Subscriber(topic, kind, lambda m, k=k: callback(k, m), queue_size=5)
            for k, topic, kind in specs]
    deadline, good_since = time.monotonic()+args.timeout, None
    master = rosgraph.Master(rospy.get_name())
    graph_checked, planner_link = -10., False
    while not rospy.is_shutdown() and time.monotonic() < deadline:
        now = time.monotonic()
        if now-graph_checked >= 1.:
            try:
                subscriptions = dict(master.getSystemState()[1])
                planner_link = "/drone_0_diff_planner_node" in subscriptions.get("/simulation/cloud", [])
            except Exception:
                planner_link = False
            graph_checked = now
        good = all(k in samples and now-samples[k][0] < 0.5 for k, _, _ in specs)
        good = good and planner_link
        if good:
            rgb, cloud, pose = [samples[k][1] for k in ["rgb", "cloud", "observation"]]
            stamps = [m.header.stamp.to_sec() for m in [rgb, cloud, pose]]
            good = (len(rgb.data) > 0 and cloud.width > 0 and cloud.point_step >= 12
                    and len(cloud.data) >= cloud.width * cloud.point_step
                    and cloud.header.frame_id == "world"
                    and max(stamps)-min(stamps) < 0.15
                    and all(-0.05 <= rospy.get_time()-t < 0.5 for t in stamps)
                    and expected_scene in ("office", "neighborhood", "timber_house", "industrial_factory",
                                           "logistics_warehouse", "city_park", "science_museum",
                                           "scene63", "scene55", "scene58", "scene14", "scene39")
                    and samples["map"][1].width > 0
                    and samples["scene"][1].data == expected_scene)
        if good and profile != 'baseline':
            raw = samples['raw'][1]
            good = (samples['profile'][1].data == expected
                    and (raw.encoding,raw.width,raw.height,raw.step) == ('rgb8',640,480,1920)
                    and len(raw.data) == 640*480*3
                    and 'paired' in samples and now-samples['paired'][0]<.5)
        if args.flight_ready:
            good = good and "flight" in samples and samples["flight"][1].connected
        good_since = (good_since or now) if good else None
        if good_since and now-good_since >= 1.0:
            print("PASS: fresh SO3 + planner subscribed to Unity cloud + nonempty map + paired Unity observations for 1 second")
            return 0
        time.sleep(0.05)
    missing = [k for k, _, _ in specs if k not in samples or time.monotonic()-samples[k][0] >= 0.5]
    print("FAIL: Unity observations not ready; missing/stale=" + repr(missing) + "; planner_cloud_link=" + str(planner_link) + "; also check cloud, stamps and frame_id")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

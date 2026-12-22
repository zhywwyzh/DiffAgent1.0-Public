"""Run the real readiness loop with controlled transport/time, including failure cases."""
import contextlib
import importlib.util
import io
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace as N
import unittest
from unittest.mock import patch


class SensorHealthTests(unittest.TestCase):
    def run_check(self, scene='office', cloud_data=bytes(12), stale_topic=None, planner_link=True, expected_scene='office', flight_connected=None):
        clock = [0.0]
        subscriptions = []
        rospy = ModuleType('rospy')
        rospy.myargv = lambda: ['health', '--timeout', '2']+(['--flight-ready'] if flight_connected is not None else [])
        rospy.init_node = lambda *a, **kw: None
        rospy.get_param = lambda *a: expected_scene
        rospy.get_time = lambda: 10.
        rospy.get_name = lambda: '/health_test'
        rospy.is_shutdown = lambda: False
        def send(topic, callback):
            msg = N(header=N(stamp=N(to_sec=lambda: 10.), frame_id='world'),
                    width=1, point_step=12, data=cloud_data if topic.endswith('cloud') else b'image')
            if topic.endswith('scene'): msg.data = scene
            if topic == '/mavros/state': msg.connected = flight_connected
            callback(msg)
        def subscribe(topic, kind, callback, **kw):
            subscriptions.append((topic, callback))
            send(topic, callback)
            return N()
        def sleep(seconds):
            clock[0] += seconds
            for topic, callback in subscriptions:
                if topic != stale_topic: send(topic, callback)
        rospy.Subscriber = subscribe
        modules = {'rospy': rospy}
        graph = ModuleType('rosgraph')
        graph.Master = lambda _: N(getSystemState=lambda: [[],[('/simulation/cloud',['/drone_0_diff_planner_node'] if planner_link else [])],[]])
        modules['rosgraph'] = graph
        for name, types in {'nav_msgs.msg':['Odometry'], 'sensor_msgs.msg':['CompressedImage','PointCloud2'], 'std_msgs.msg':['Empty','String'], 'mavros_msgs.msg':['State']}.items():
            m = ModuleType(name)
            for t in types: setattr(m,t,type(t,(),{}))
            modules[name] = m
        with patch.dict(sys.modules, modules):
            path = Path(__file__).resolve().parents[1]/'ros/diff_exec_unity_bridge/scripts/sensor_health.py'
            spec = importlib.util.spec_from_file_location('health_under_test',path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        module.time = N(monotonic=lambda:clock[0],sleep=sleep)
        with contextlib.redirect_stdout(io.StringIO()):
            return module.main()

    def test_flight_readiness_requires_connected_state(self):
        self.assertEqual(self.run_check(flight_connected=False),1)
        self.assertEqual(self.run_check(flight_connected=True),0)

    def test_matching_scene_and_live_observations_pass(self):
        for scene in ('office', 'neighborhood', 'timber_house', 'industrial_factory',
                      'logistics_warehouse', 'city_park', 'science_museum',
                      'scene63', 'scene55', 'scene58', 'scene14', 'scene39'):
            with self.subTest(scene=scene):
                self.assertEqual(self.run_check(scene=scene,expected_scene=scene),0)

    def test_wrong_scene_fails(self):
        self.assertEqual(self.run_check(scene='neighborhood'),1)

    def test_new_timber_scene_requires_matching_configuration(self):
        self.assertEqual(self.run_check(scene='timber_house',expected_scene='timber_house'),0)
        self.assertEqual(self.run_check(scene='timber_house',expected_scene='office'),1)

    def test_unknown_environment_cannot_pass(self):
        self.assertEqual(self.run_check(scene='typo',expected_scene='typo'),1)

    def test_empty_cloud_payload_fails(self):
        self.assertEqual(self.run_check(cloud_data=b''),1)

    def test_stale_stream_cannot_pass_sustained_readiness(self):
        self.assertEqual(self.run_check(stale_topic='/simulation/cloud'),1)

    def test_planner_must_subscribe_to_actual_unity_cloud(self):
        self.assertEqual(self.run_check(planner_link=False),1)

    def test_stale_occupancy_map_fails(self):
        self.assertEqual(self.run_check(stale_topic='/drone_0_diff_planner_node/grid_map/occupancy_inflate'),1)


if __name__ == '__main__': unittest.main()

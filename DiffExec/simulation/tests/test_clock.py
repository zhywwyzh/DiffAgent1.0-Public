import importlib.util
from pathlib import Path
import sys
import types
import unittest


class ClockTests(unittest.TestCase):
    def test_wall_clock_steps_cannot_step_simulation_time(self):
        ros=types.ModuleType('rospy');messages=types.ModuleType('rosgraph_msgs.msg');messages.Clock=object
        saved={k:sys.modules.get(k) for k in ('rospy','rosgraph_msgs.msg')}
        sys.modules.update(rospy=ros);sys.modules['rosgraph_msgs.msg']=messages
        try:
            path=Path(__file__).resolve().parents[1]/'ros/diff_exec_unity_bridge/scripts/monotonic_clock.py'
            spec=importlib.util.spec_from_file_location('simulation_clock',path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
            clock=module.MonotonicClock(1700000000.,100.)
            self.assertEqual(clock.seconds(101.),1700000001.)
            # Subsequent wall time is deliberately not an input; camera loss
            # still ages normally because elapsed monotonic time continues.
            self.assertAlmostEqual(clock.seconds(101.6)-clock.seconds(101.),.6,places=6)
        finally:
            for k,v in saved.items():
                if v is None:sys.modules.pop(k,None)
                else:sys.modules[k]=v

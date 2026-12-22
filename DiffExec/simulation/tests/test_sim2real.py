"""Profile contract tests. No Unity installation, GPU or ROS master required."""
import json
import math
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'simulation/scripts'))
from launch import Session
from sim2real import CONFIG, configure, parameters


class SimToRealTests(unittest.TestCase):
    def test_editor_poll_retries_an_incomplete_status(self):
        session = Session(SimpleNamespace(container='fixture', scene='office', timeout=2))
        for partial in ('', '{"playing":'):
            states = [FileNotFoundError(), partial, '{"playing":true,"scenes":["Office"]}']
            with patch.object(Path, 'read_text', side_effect=states) as read, patch('launch.time.sleep'):
                session.wait_editor(True)
                self.assertEqual(read.call_count, 3)
            with patch.object(Path, 'read_text', return_value=partial), patch('launch.time.sleep'):
                with self.assertRaises(json.JSONDecodeError):
                    session.wait_editor(True)

    def test_native_camera_and_vln_agree(self):
        import yaml
        p = parameters()
        vln = configure(yaml.safe_load((CONFIG/'exec.yaml').read_text()), p)['ros']
        import xml.etree.ElementTree as ET
        launch = ROOT/'simulation/ros/diff_exec_unity_bridge/launch/simulation.launch'
        defaults = {a.get('name'):a.get('default') for a in ET.parse(launch).findall('arg')}
        focal = 240 / math.tan(math.radians(57 / 2))
        for key,expected in dict(fx=focal, fy=focal, cx=320, cy=240).items():
            self.assertNotIn(key,p)
            self.assertAlmostEqual(float(defaults[key]),expected,places=3)
            for camera in ['color','depth']:
                self.assertAlmostEqual(vln['camera'][camera+'_camera_'+key],expected,places=3)
        self.assertAlmostEqual(vln['camera']['color_camera_fov'],
                               math.degrees(2*math.atan(320/focal)),places=4)
        self.assertEqual(vln['topics']['rgb_topic'],'/simulation/rgb/raw')
        self.assertEqual(vln['pointcloud']['common']['pc_z_offset'],0)
        self.assertEqual(vln['pointcloud']['common']['pc_max_range'], 5)
        self.assertEqual(vln['pointcloud']['cloud']['cloud_accumulator_frame_count'], 3)
        self.assertLess(vln['sync']['sync_slop'], .5/p['scanRate'])
        self.assertEqual(vln['topics']['cloud_odom_topic'], '')

    def test_invalid_calibration(self):
        p = parameters()
        for key, value in [('pbr',1),('surfaceRefinement',1),('range',math.nan),('cy',480),('dropout',-1),('verticalRays',1),
                           ('horizontalRays',2.5),('delayMs',101),('supersample',True)]:
            with self.subTest(key=key), patch.object(Path,'read_text',return_value=json.dumps({**p,key:value})):
                with self.assertRaises(ValueError):
                    parameters()

    def test_hdr_probe_faces(self):
        from prepare_pbr import PROBES, ENVIRONMENTS, irradiance_cube
        probes = json.loads(PROBES.read_text())
        self.assertEqual(set(probes), set(ENVIRONMENTS))
        for cube in probes.values():
            self.assertEqual(len(cube), 6)
            self.assertTrue(all(0 < c < 8 for face in cube for c in face.values()))
        import numpy as np
        sky = np.ones((16,32,3))
        cube = irradiance_cube(sky)
        self.assertEqual(cube,[dict(x=1.,y=1.,z=1.)]*6)
        sky[:8,:,0] = 2.
        cube = irradiance_cube(sky)
        self.assertGreater(cube[2]['x'],cube[3]['x'])
        with self.assertRaises(ValueError):
            irradiance_cube(sky[:8])

    def test_profiles_and_seed_dispatched(self):
        cmd = ['bash',str(ROOT/'scripts/start_simulation.sh'),'--dry-run']
        self.assertEqual(json.loads(subprocess.check_output(cmd))['profile'], 'baseline')
        plan = json.loads(subprocess.check_output(cmd+['--profile','randomized','--seed','31']))
        self.assertEqual((plan['profile'],plan['seed']),('randomized',31))
        for invalid in (['--seed','-1'],['--profile','unknown']):
            self.assertNotEqual(subprocess.run(cmd+invalid,capture_output=True).returncode,0)

    def test_session_mismatch_is_rejected(self):
        args = SimpleNamespace(container=None,scene='office',profile='realistic',seed=42,
                               master_port=11311,tcp_port=10000,model_url='',install='auto',timeout=30)
        session = Session(args)
        record = vars(args).copy()
        with self.assertRaisesRegex(RuntimeError,'Calibration changed'):
            session.check_backend(record)
        record['calibration_hash'] = session.calibration_hash
        session.check_backend(record)
        for mismatch in (dict(profile='baseline'),dict(seed=43)):
            with self.assertRaisesRegex(RuntimeError,'profile or seed'):
                session.check_backend({**record, **mismatch})
        for component in ('sim','vln','check'):
            self.assertIn('SIM_PROFILE=realistic',session.command(component))
            self.assertIn('SIM_SEED=42',session.command(component))

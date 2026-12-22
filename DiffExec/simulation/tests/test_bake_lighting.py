"""Check optional detail staging without downloading files or running Unity."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'simulation/scripts'))
import bake_lighting
from install_unity import RUNTIME_FILES
from sim2real import parameters


class BakeLightingTests(unittest.TestCase):
    def test_opt_in_settings_and_installer(self):
        config = parameters()
        self.assertTrue(config['bakedLighting'] and config['detailMeshes'])
        for name in RUNTIME_FILES:
            self.assertTrue((ROOT/'simulation/unity/Assets/DiffExecSimulation'/name).is_file())
        with patch.object(Path, 'read_text', return_value=json.dumps({**config, 'detailMeshes': 1})):
            with self.assertRaises(ValueError):
                parameters()

    def test_existing_details_do_not_require_network_or_allow_overwriting(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            (project/'Assets').mkdir()
            data = project/'download'
            data.write_bytes(b'detail')
            meta = dict(sha256=hashlib.sha256(data.read_bytes()).hexdigest())
            (project/'detail_sources.json').write_text(json.dumps({'model.fbx':meta}))
            with patch.object(bake_lighting, 'CONFIG', project), patch.object(bake_lighting, 'cached', return_value=data) as fetch:
                bake_lighting.stage_details(project)
                bake_lighting.stage_details(project)
                fetch.assert_called_once_with('model.fbx',meta)
                original = project/'Assets/DiffExecDetails/model.fbx'
                original.write_bytes(b'local edits')
                with self.assertRaises(ValueError):
                    bake_lighting.stage_details(project)
                self.assertEqual(original.read_bytes(), b'local edits')

    def test_open_editor_is_rejected_before_copying(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            (project/'Assets/Scenes').mkdir(parents=True)
            (project/'Assets/Scenes/MainScene.unity').touch()
            (project/'Temp').mkdir()
            (project/'Temp/UnityLockfile').touch()
            with patch.object(sys, 'argv', ['bake_lighting.py','--project', directory, '--editor','Unity']), \
                    patch('sys.stderr'), self.assertRaises(SystemExit):
                bake_lighting.main()
            self.assertFalse((project/'Assets/DiffExecDetails').exists())

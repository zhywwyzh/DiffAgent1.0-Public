import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'simulation/scripts'))
from configure import create
from launch import Session, main as launch_main, read_config
from preflight import export_logs, inspect_session, redact
from single_case import selected, run_single
from viewer import Feed, snapshot, viewer_command
from viewer_nr import ComparisonFeed


class UserWorkflow(unittest.TestCase):
    def test_config_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)/'测试 目录'
            (folder/'ProjectSettings').mkdir(parents=True)
            (folder/'ProjectSettings/ProjectVersion.txt').touch()
            editor=folder/'Unity'
            editor.touch()
            config=folder/'config'
            with contextlib.redirect_stdout(io.StringIO()):
                create(config,editor,folder,'img')
            self.assertEqual(read_config(config)['UNITY_PROJECT'],str(folder))
            self.assertEqual(read_config(config)['UNITY_EDITOR_MODE'],'gui')
            with self.assertRaises(FileExistsError):
                create(config,editor,folder,'other')
            self.assertEqual(read_config(config)['SIMULATION_IMAGE'],'img')

    def test_dry_run_does_not_create_session(self):
        with tempfile.TemporaryDirectory() as tmp, patch('launch.ROOT',Path(tmp)):
            s=Session(SimpleNamespace(container=None))
            self.assertFalse(s.directory.exists())

    def test_stop_cleans_only_orphan_lock_from_config_or_stale_record(self):
        with tempfile.TemporaryDirectory() as tmp, patch('launch.ROOT', Path(tmp)):
            project = Path(tmp)/'测试 工程'
            lock = project/'Temp/UnityLockfile'
            lock.parent.mkdir(parents=True)
            sibling = lock.parent/'other'
            sibling.touch()
            for recorded in (False, True):
                with self.subTest(recorded=recorded):
                    lock.touch()
                    if recorded:
                        directory = Session(SimpleNamespace(container='fixture')).directory
                        directory.mkdir(parents=True, exist_ok=True)
                        (directory/'editor.json').write_text(json.dumps(
                            dict(pid=os.getpid(), start_ticks='old', project=str(project), mode='gui')))
                    args = ['launch.py', '--stop', '--container', 'fixture',
                            '--unity-project', '' if recorded else str(project)]
                    log = io.StringIO()
                    with patch.object(sys, 'argv', args), patch('launch.os.killpg') as kill, \
                            contextlib.redirect_stdout(log):
                        launch_main()
                    kill.assert_not_called()
                    self.assertFalse(lock.exists())
                    self.assertTrue(sibling.exists())
                    self.assertIn('已清理', log.getvalue())
                    self.assertIn(str(lock), log.getvalue())

    def test_doctor_identifies_orphan_without_removing_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            for name in ('Temp/UnityLockfile', 'ProjectSettings/ProjectVersion.txt',
                         'Packages/manifest.json', 'Assets/Scenes/MainScene.unity', 'Assets/Scenes/Office.unity'):
                path = project/name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            (project/'ProjectSettings/ProjectVersion.txt').write_text('m_EditorVersion: 2022.3.60f1c1')
            session = Session(SimpleNamespace(project=tmp, editor=sys.executable, container=None,
                image='example', install='auto', scene='office', master_port=11331, tcp_port=10031))
            session.container_info = Mock(return_value=None)
            session.model_ready = Mock(return_value=True)
            session.port_in_use = Mock(return_value=False)
            log = io.StringIO()
            with patch('preflight.output', return_value='2022.3.60f1c1'), \
                    patch.dict(os.environ, DISPLAY=':0'), contextlib.redirect_stdout(log):
                inspect_session(session, 'Office')
            self.assertIn('残留工程锁', log.getvalue())
            self.assertTrue((project/'Temp/UnityLockfile').exists())

    def test_session_path(self):
        with self.assertRaises(ValueError):
            Session(SimpleNamespace(container='../other'))

    def test_preflight_fails_on_placeholder(self):
        args=SimpleNamespace(project='/absolute/path/to/project',editor='/absolute/path/to/Unity',
                             container=None,image='example',install='auto',scene='office',model_script='',
                             master_port=11331, tcp_port=10031)
        s=Session(args)
        s.container_info=Mock(return_value=None)
        s.model_ready=Mock(return_value=True)
        s.port_in_use=Mock(return_value=False)
        log=io.StringIO()
        with patch('preflight.output',return_value='ok'),contextlib.redirect_stdout(log):
            with self.assertRaises(RuntimeError):
                inspect_session(s,'Office')
        self.assertIn('[失败] UNITY_EDITOR', log.getvalue())
        self.assertIn('[失败] UNITY_PROJECT', log.getvalue())

    def test_export_only_selected_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            s=Session(SimpleNamespace(container=None,scene='office',install='prebuilt'))
            s.directory=Path(tmp)
            (s.directory/'sim.log').write_text('log\naccess token=mysecret\n/home/user123/dir\n')
            (s.directory/'model.log').symlink_to(s.directory/'sim.log')
            (s.directory/'.env.unity').write_text('abc')
            with contextlib.redirect_stdout(io.StringIO()):
                export_logs(s,s.directory)
            with zipfile.ZipFile(next(s.directory.glob('*.zip'))) as f:
                self.assertEqual(set(f.namelist()),{'info.json','sim.log'})
                self.assertNotIn(b'mysecret', f.read('sim.log'))
                self.assertNotIn(b'user123', f.read('sim.log'))
        self.assertNotIn('foo@example.org',redact('foo@example.org'))

    def test_terminal_owner(self):
        s=Session(SimpleNamespace(container=None,component='all',scene='office',install='prebuilt',
                                  master_port=11331,tcp_port=10031,debug=False,model_url='unused',
                                  timeout=read_config(ROOT/'docker/.env.unity.example')['READY_TIMEOUT']))
        self.assertIn('DIFF_EXEC_MANAGED_SESSION=1',s.command('terminal'))
        self.assertNotIn('DIFF_EXEC_MANAGED_SESSION=1',s.command('sim'))
        s.a.component='terminal'
        self.assertNotIn('DIFF_EXEC_MANAGED_SESSION=1',s.command('terminal'))

    def test_single_case_uses_manifest(self):
        self.assertEqual(selected('office_029')['scene'],'office')
        for name in ['../../office_029','office_777','--all','office_029,office_030']:
            with self.assertRaises(ValueError):
                selected(name)

    def test_single_case_refuses_existing_session(self):
        session=Mock(a=SimpleNamespace(case='office_029',scene='office',editor_mode='batch'))
        session.active.return_value={'scene':'office'}
        with self.assertRaises(RuntimeError):
            run_single(session)
        session.stop_all.assert_not_called()
        session.ensure_container.assert_not_called()

    def test_feed_does_not_present_stale_images(self):
        feed=Feed()
        with patch('viewer.time.monotonic',return_value=1.0):
            self.assertFalse(feed.read()['live'])
            feed.put('pose',[1,2,3,4])
            feed.put('rgb',[0,'jpeg'])
            self.assertTrue(feed.read()['live'])
        with patch('viewer.time.monotonic',return_value=3.0):
            feed.put('pose',[1.01,2,3,4])
            self.assertFalse(feed.read()['live'])
            self.assertEqual(len(feed.read()['trajectory']),1)
            feed.put('pose',[1.2,2,3,4])
            self.assertEqual(len(feed.read()['trajectory']),2)

    def test_comparison_keeps_source_and_rejects_stale_results(self):
        source = dict(live=True, rgb=[2.5, 'anBlZw=='], pose=[1, 2, 3, 4],
                      age=dict(pose=0.1, rgb=0.2))
        renderer = Mock()
        renderer.render.return_value = ['image'] * 5
        feed = ComparisonFeed(8765, renderer)
        with patch.object(feed, '_request') as request, patch('viewer_nr.encode', return_value='nr'):
            request.side_effect = lambda: dict(source)
            with patch('viewer_nr.time.monotonic', side_effect=[1, 1.05, 2, 2.9, 3]):
                result = feed.read()
                self.assertEqual(result['rgb'], source['rgb'])
                self.assertEqual(result['nr'], ['nr'] * 5)
                renderer.render.assert_called_once_with(b'jpeg')
                self.assertEqual(feed.read(), {'live': False})
                source['live'] = False
                renderer.reset_mock()
                self.assertEqual(feed.read(), {'live': False})
                renderer.render.assert_not_called()

    def test_viewer_uses_registered_ports_and_checks_ownership(self):
        args = SimpleNamespace(container='test-viewer', install='local', port=8766,
                               master_port=None, tcp_port=None)
        session = Session(args)
        record = dict(scene='neighborhood', master_port=11331, tcp_port=10031,
                      remote='/tmp/test-viewer.json', token='test-token')
        with tempfile.TemporaryDirectory() as tmp, patch('launch.run') as probe:
            session.directory = Path(tmp)
            with self.assertRaises(RuntimeError):
                viewer_command(session)
            probe.assert_not_called()
            (session.directory/'sim.json').write_text(json.dumps(record))
            probe.return_value.stdout = 'true'
            backend, cmd = viewer_command(session)
            self.assertEqual(backend, record)
            for env in ('ROS_MASTER_URI=http://127.0.0.1:11331', 'TCP_PORT=10031',
                        'SIMULATION_INSTALL=local'):
                self.assertIn(env, probe.call_args.args[0])
                self.assertIn(env, cmd)
            self.assertEqual(cmd[-3:], ['--serve', '--port', '8766'])
            self.assertNotIn('-t', cmd)
            for master, tcp in ((11311, 10031), (11331, 10000)):
                args.master_port, args.tcp_port = master, tcp
                with self.assertRaisesRegex(RuntimeError, 'ports differ'):
                    viewer_command(session)
            args.master_port, args.tcp_port = 11331, 10031
            probe.return_value.stdout = 'false'
            with self.assertRaises(RuntimeError):
                viewer_command(session)
            probe.side_effect = subprocess.CalledProcessError(1, ['docker', 'exec'])
            with self.assertRaises(subprocess.CalledProcessError):
                viewer_command(session)

    def test_snapshot_refuses_stale_frames_and_preserves_existing_files(self):
        frame = dict(live=False, rgb=[2.5, 'anBlZw=='], pose=[1, 2, 3, 4], fps=6)
        with tempfile.TemporaryDirectory() as tmp, patch('urllib.request.build_opener') as opener:
            dest = Path(tmp)/'snapshot'
            request = opener.return_value.open
            request.side_effect = lambda url: io.BytesIO(json.dumps(frame).encode())
            with self.assertRaises(RuntimeError):
                snapshot(8766, dest)
            request.assert_called_once_with('http://127.0.0.1:8766/frame')
            self.assertFalse(dest.exists())
            frame['live'] = True
            with contextlib.redirect_stdout(io.StringIO()):
                snapshot(8766, dest)
            self.assertEqual((dest/'camera.jpg').read_bytes(), b'jpeg')
            state = json.loads((dest/'state.json').read_text())
            self.assertEqual(state['image_stamp'], 2.5)
            self.assertNotIn('rgb', state)
            with self.assertRaises(FileExistsError):
                snapshot(8766, dest)


if __name__ == '__main__':
    unittest.main()

import argparse
import json
import os
import socket
import subprocess
import sys
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT/'simulation/scripts'))
sys.path.insert(0, str(ROOT/'simulation/examples'))
import launch
import prepare
import preflight
from run import Runner
from tcp_ports import add_port_arguments, listening


class PassiveListenerTest(unittest.TestCase):
    def test_annotation_checks_ports_and_rejects_frozen_corpus_without_ros_install(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'manifest.json').write_text(json.dumps({'artifact_sha256': {'case.json': 'frozen'}}))
            argv = ['prepare.py', 'capture', '--corpus', tmp, '--output', str(root/'requests'),
                    '--editor-output', tmp, '--editor-log', str(root/'editor.log'),
                    '--master-port', '11331', '--tcp-port', '10031']
            with patch.object(sys, 'argv', argv), patch.object(Runner, 'listening', return_value=False) as listen:
                with self.assertRaisesRegex(SystemExit, 'Refusing to modify a frozen corpus'):
                    prepare.main()
                self.assertEqual(listen.call_args_list, [call(11331), call(10031)])

    def test_port_arguments_control_listener_checks_and_docker_environment(self):
        parser = argparse.ArgumentParser()
        add_port_arguments(parser)
        for argv, master, tcp in [([], 11311, 10000),
                                  (['--master-port', '11331', '--tcp-port', '10031'], 11331, 10031)]:
            with self.subTest(argv=argv):
                args = parser.parse_args(argv)
                args.container = 'algorithm'
                args.install = 'local'
                runner = Runner(args)
                with patch.object(runner, 'listening', return_value=False) as listening:
                    self.assertTrue(runner.ports_free())
                    self.assertEqual(listening.call_args_list, [call(master), call(tcp)])
                with patch('run.subprocess.run') as execute:
                    runner.docker(['rosnode', 'list'])
                    execute.assert_called_once_with(
                        ['docker', 'exec', '-e', f'ROS_MASTER_URI=http://127.0.0.1:{master}',
                         '-e', f'TCP_PORT={tcp}', '-e', 'SIMULATION_INSTALL=local',
                         'algorithm', 'rosnode', 'list'], check=True)

    def test_endpoint_readiness_does_not_create_a_client(self):
        self.assertIs(launch.Session.port_in_use, listening)
        self.assertIs(Runner.listening, listening)
        with socket.socket() as endpoint:
            endpoint.bind(('127.0.0.1',0));endpoint.listen();port=endpoint.getsockname()[1]
            self.assertTrue(Runner.listening(port))
            self.assertTrue(launch.Session.port_in_use(port))
            endpoint.setblocking(False)
            with self.assertRaises(BlockingIOError):endpoint.accept()
        self.assertFalse(Runner.listening(port))


class LauncherPortsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.args = SimpleNamespace(container='port-test', scene='office', master_port=11331,
                                    tcp_port=10031, install='auto', image='fixture', timeout=600,
                                    model_url='http://localhost/v1', component='all', debug=False,
                                    editor=sys.executable, project=str(self.root), editor_mode='batch')
        self.session = launch.Session(self.args)
        self.session.directory = self.root
        self.session.editor_output = self.root/'unity'
        self.session.editor_log = self.root/'editor.log'

    def test_cli_overrides_environment_and_literal_config(self):
        config = self.root/'config'
        config.write_text('ROS_MASTER_PORT=11321\nTCP_PORT=10021\n')
        env = {k: v for k, v in os.environ.items() if k not in ('ROS_MASTER_PORT', 'TCP_PORT')}
        cmd = ['bash', ROOT/'scripts/start_simulation.sh', '--config', config, '--dry-run']
        for flags, variables, expected in [
                ([], {}, (11321, 10021)),
                ([], {'TCP_PORT':'10032'}, (11321, 10032)),
                (['--master-port', '11331', '--tcp-port=10031'],
                 {'ROS_MASTER_PORT':'11332', 'TCP_PORT':'10032'}, (11331, 10031))]:
            result = subprocess.run(cmd+flags, env={**env, **variables}, check=True,
                                    capture_output=True, text=True)
            plan = json.loads(result.stdout)
            self.assertEqual((plan['master_port'], plan['tcp_port']), expected)
        for port in ('0', '65536', '11321'):
            result = subprocess.run(cmd+['--tcp-port', port], env=env, capture_output=True)
            self.assertEqual(result.returncode, 2)

    def test_ports_reach_new_containers_and_each_exec(self):
        with patch.object(self.session, 'container_info', return_value=None), patch.object(launch, 'run') as run:
            self.session.ensure_container()
            create = run.call_args.args[0]
            self.assertEqual(create[:2], ['docker', 'run'])
            self.session.docker('/usr/local/bin/diff-exec-entrypoint', 'rosservice', 'call', '/simulation/reset_fault')
            reset = run.call_args.args[0]
        for command in [create, reset] + [self.session.command(a) for a in ('sim', 'vln', 'check', 'terminal')]:
            end = command.index(self.args.image if command == create else self.args.container)
            self.assertIn('ROS_MASTER_URI=http://127.0.0.1:11331', command[:end])
            self.assertIn('TCP_PORT=10031', command[:end])

    def test_busy_endpoint_stops_launch_and_mismatched_backend_is_rejected(self):
        with patch.object(self.session, 'port_in_use', side_effect=[False, True]) as probe:
            with self.assertRaisesRegex(RuntimeError, '10031'):
                self.session.start_component('sim')
            self.assertEqual(probe.call_args_list, [call(11331), call(10031)])
        with self.assertRaisesRegex(RuntimeError, '--master-port'):
            self.session.check_backend(dict(scene='office', master_port=11311, tcp_port=10031))

    def test_doctor_checks_selected_ports(self):
        for file in ['Assets/Scenes/MainScene.unity', 'Assets/Scenes/Office.unity',
                     'Packages/manifest.json', 'ProjectSettings/ProjectVersion.txt']:
            path = self.root/file
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('m_EditorVersion: 2022.3.60f1c1\n')
        self.session.container_info = Mock(return_value=None)
        self.session.model_ready = Mock(return_value=True)
        self.session.port_in_use = Mock(return_value=False)
        with patch.object(preflight, 'output', return_value='2022.3.60f1c1'), \
                patch.dict(os.environ, DISPLAY=':0'), patch('builtins.print'):
            preflight.inspect_session(self.session, 'Office')
        self.assertEqual(self.session.port_in_use.call_args_list, [call(11331), call(10031)])

    def test_editor_receives_port_and_cannot_be_reused_with_a_different_one(self):
        scenes = self.root/'Assets/Scenes'
        scenes.mkdir(parents=True)
        (scenes/'MainScene.unity').touch()
        (scenes/'Office.unity').touch()
        self.session.wait_editor = Mock()
        with patch.object(subprocess, 'Popen', return_value=Mock(pid=os.getpid())) as start:
            self.session.ensure_editor()
            command = start.call_args.args[0]
            self.assertEqual(command[command.index('-diffVlnTcpPort')+1], '10031')
            self.assertEqual(command[command.index('-diffVlnScene')+1], 'office')
            self.assertIn('-force-glcore', command)
            self.args.tcp_port = 10032
            with self.assertRaisesRegex(RuntimeError, '--tcp-port'):
                self.session.ensure_editor()
            start.assert_called_once()


if __name__=='__main__':unittest.main()

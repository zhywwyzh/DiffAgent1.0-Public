from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from unittest.mock import Mock, patch
from types import SimpleNamespace
from urllib.error import URLError

ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('unity_launch',ROOT/'simulation/scripts/launch.py')
launch=importlib.util.module_from_spec(spec);spec.loader.exec_module(launch)
spec=importlib.util.spec_from_file_location('unity_preflight',ROOT/'simulation/scripts/preflight.py')
preflight=importlib.util.module_from_spec(spec);spec.loader.exec_module(preflight)
spec=importlib.util.spec_from_file_location('unity_case',ROOT/'simulation/scripts/single_case.py')
single_case=importlib.util.module_from_spec(spec);spec.loader.exec_module(single_case)

ENTRIES = {'start_diff_exec.sh': 'all', 'run_exec_runtime_release.sh': 'vln'}


class LauncherTests(unittest.TestCase):
    def test_configuration_is_literal_and_cannot_execute_shell(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'settings';path.write_text('UNITY_PROJECT="/a path/工程"\nMODEL_START_SCRIPT=$(touch /tmp/should-not-exist)\n')
            parsed=launch.read_config(path)
            self.assertEqual(parsed['UNITY_PROJECT'],'/a path/工程')
            self.assertEqual(parsed['MODEL_START_SCRIPT'],'$(touch /tmp/should-not-exist)')
    def test_command_scene_overrides_config_without_docker(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'settings';path.write_text('SCENE=office\nSIMULATION_IMAGE=fixture:ready\n')
            env={k:v for k,v in os.environ.items() if k not in ('SCENE','SIMULATION_IMAGE')}
            result=subprocess.run(['bash',str(ROOT/'scripts/start_simulation.sh'),'--env','unity','--scene','timber_house','--config',str(path),'--dry-run'],env=env,capture_output=True,text=True,check=True)
            plan=json.loads(result.stdout);self.assertEqual(plan['component'],'sim');self.assertEqual(plan['scene'],'timber_house');self.assertEqual(plan['image'],'fixture:ready')
    def test_vln_entry_dispatches_terminal(self):
        result=subprocess.run(['bash',str(ROOT/'scripts/run_exec_runtime_release.sh'),'--env=unity','--scene','office','--terminal','--dry-run'],capture_output=True,text=True,check=True)
        self.assertEqual(json.loads(result.stdout)['component'],'terminal')
    def test_complete_launcher_remains_all_components(self):
        result=subprocess.run(['bash',str(ROOT/'scripts/start_diff_exec.sh'),'--env','unity','--scene','neighborhood','--dry-run'],capture_output=True,text=True,check=True)
        self.assertEqual(json.loads(result.stdout)['component'],'all')
    def test_both_env_forms_dispatch_from_either_entry(self):
        for script, component in ENTRIES.items():
            for args in (['--env', 'unity'], ['--env=unity']):
                with self.subTest(script=script, args=args):
                    result = subprocess.run(
                        ['bash', ROOT/'scripts'/script, '--scene', 'office', *args, '--dry-run'],
                        check=True, text=True, capture_output=True)
                    self.assertEqual(json.loads(result.stdout)['component'], component)

    def test_unity_is_default_and_rejects_unknown_backends(self):
        for name, component in ENTRIES.items():
            script = ROOT/'scripts'/name
            plan = subprocess.check_output(['bash', script, '--dry-run'], text=True)
            self.assertEqual(json.loads(plan)['component'], component)
            for args in (['--env'], ['--env='], ['--env', 'unknown'], ['--env=unknown'],
                         ['--env=unity', '--env', 'bad'], ['--env=bad', '--env=unity']):
                with self.subTest(script=name, args=args):
                    result = subprocess.run(['bash', script, '--dry-run', *args],
                                            text=True, capture_output=True)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn('--env', result.stderr)

    def test_only_complete_session_marks_its_terminal_as_managed(self):
        args = SimpleNamespace(container='fixture', scene='office', component='all',
                               master_port=11331, tcp_port=10031,
                               model_url='http://localhost/v1', timeout=600, install='local', debug=True)
        session = launch.Session(args)
        marker = 'DIFF_EXEC_MANAGED_SESSION=1'
        self.assertIn(marker, session.command('terminal'))
        self.assertEqual(session.command('terminal')[-1], '--debug')
        for action in ('vln', 'sim', 'check'):
            self.assertNotIn(marker, session.command(action))
            self.assertIn('SIMULATION_INSTALL=local', session.command(action))
        args.component = 'terminal'
        self.assertNotIn(marker, session.command('terminal'))

    def test_explicit_missing_config_is_an_error(self):
        with tempfile.TemporaryDirectory() as temp:
            result = subprocess.run(['bash', ROOT/'scripts/start_simulation.sh', '--config',
                                     Path(temp)/'missing.env', '--dry-run'], text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('missing.env', result.stderr)

    def test_failed_preflight_command_is_not_an_empty_result(self):
        with self.assertRaises(subprocess.CalledProcessError) as caught:
            preflight.output(sys.executable, '-c', 'raise SystemExit(9)')
        self.assertEqual(caught.exception.returncode, 9)
        for error in (FileNotFoundError('docker'), subprocess.TimeoutExpired('docker', 10)):
            with patch.object(subprocess, 'run', side_effect=error):
                with self.assertRaises(type(error)):
                    preflight.output('docker', 'info')
                with self.assertRaises(type(error)):
                    preflight.has_build_marker('fixture', {'Image': 'id'})

    def test_docker_inspection_errors_do_not_create_a_container(self):
        session = launch.Session(SimpleNamespace(container='fixture', image='image'))
        with tempfile.TemporaryDirectory() as temp:
            session.editor_output = Path(temp)
            error = subprocess.CalledProcessError(1, 'docker')
            for names in ('fixture\n', ''):
                with patch.object(launch, 'run', side_effect=[Mock(), Mock(stdout=names), error]) as run:
                    with self.assertRaises(subprocess.CalledProcessError):
                        session.ensure_container()
                    self.assertEqual(run.call_count, 3)
                    self.assertIn('inspect', run.call_args.args[0])

    def test_failed_or_malformed_ownership_probe_is_not_an_idle_component(self):
        session = launch.Session(SimpleNamespace(container='fixture'))
        with tempfile.TemporaryDirectory() as temp:
            session.directory = Path(temp)
            launch.save(Path(temp)/'sim.json', {'remote':'/tmp/record', 'token':'owned'})
            session.docker = Mock(side_effect=subprocess.CalledProcessError(1, 'docker'))
            with self.assertRaises(subprocess.CalledProcessError):
                session.active('sim')
            session.docker = Mock(return_value=Mock(stdout='not JSON'))
            with self.assertRaises(json.JSONDecodeError):
                session.active('sim')

    def test_invalid_editor_status_is_not_a_readiness_wait(self):
        session = launch.Session(SimpleNamespace(container='fixture', timeout=600))
        with tempfile.TemporaryDirectory() as temp:
            session.editor_output = Path(temp)
            (Path(temp)/'runtime-status.json').write_text('invalid')
            with self.assertRaises(json.JSONDecodeError):
                session.wait_editor(True)

    def test_health_probe_failure_cannot_start_a_second_model(self):
        args = SimpleNamespace(container='fixture', model_url='http://fixture/v1', model_script='model.sh')
        session = launch.Session(args)
        with patch.object(launch.urllib.request, 'build_opener') as opener, patch.object(subprocess, 'Popen') as start:
            opener.return_value.open.side_effect = URLError('invalid host')
            with self.assertRaises(URLError):
                session.ensure_model(allow_start=True)
            start.assert_not_called()

    def test_single_case_passes_the_install_choice_and_does_not_retry(self):
        session = Mock(container='fixture', editor_output=Path('output'), editor_log=Path('editor.log'))
        session.active.return_value = None
        session.port_in_use.return_value = False
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp)/'Temp').mkdir()
            (Path(temp)/'Temp/UnityLockfile').touch()
            session.check_project_lock = launch.Session.check_project_lock
            session.a = SimpleNamespace(case='office_029', scene='office', editor_mode='batch',
                                        output_mode='3d',
                                        master_port=11331, tcp_port=10031,
                                        project=temp, results=Path(temp), install='prebuilt',
                                        model_url='http://fixture/v1')
            with patch.object(subprocess, 'run', side_effect=[Mock(returncode=0), Mock(returncode=1)]) as run:
                with self.assertRaisesRegex(RuntimeError, '单例未通过'):
                    single_case.run_single(session)
            self.assertEqual(run.call_count, 2)
            command = run.call_args.args[0]
            self.assertEqual(command[2:5], ['run', '--case', 'office_029'])
            self.assertEqual([c.args[0] for c in session.port_in_use.call_args_list], [11331, 10031])
            self.assertEqual(command[command.index('--master-port')+1], '11331')
            self.assertEqual(command[command.index('--tcp-port')+1], '10031')
            self.assertEqual(command[command.index('--install')+1], 'prebuilt')
            self.assertEqual(command[command.index('--output-mode')+1], '3d')
            session.stop_editor.assert_called_once()
            session.stop_model.assert_called_once()

    def test_dev_bootstrap_and_install_selection(self):
        # Exercise the real shell branches with isolated paths and tiny setup scripts.
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            def fixture(path):
                script = (ROOT/path).read_text()
                for prefix in ('/opt/', '/build/', '/workspace/'):
                    # The test directory can itself contain spaces and /build/.
                    script = script.replace(prefix, '"$FIXTURE_ROOT"'+prefix)
                return script
            env_script = root/'workspace/simulation/scripts/environment.sh'
            env_script.parent.mkdir(parents=True)
            env_script.write_text(fixture('simulation/scripts/environment.sh'))
            entry = fixture('docker/entrypoint-simulation.sh')
            def execute(mode):
                return subprocess.run(['bash', '-c', entry, '_', 'bash', '-c',
                                       'echo "$ROS_DISTRO:${DIFF_EXEC_ACTIVE_INSTALL-unbuilt}"'],
                                      env={'SIMULATION_INSTALL':mode, 'PATH':os.environ['PATH'], 'FIXTURE_ROOT':temp},
                                      text=True, capture_output=True)
            ros = root/'opt/ros/noetic/setup.bash'
            ros.parent.mkdir(parents=True)
            ros.write_text('export ROS_DISTRO=noetic\n')
            (root/'build').mkdir()
            self.assertEqual(execute('auto').stdout.strip(), 'noetic:unbuilt')
            for mode in ('local', 'prebuilt', 'invalid'):
                self.assertNotEqual(execute(mode).returncode, 0)
            image = root/'opt/diff-exec'
            image.mkdir()
            (image/'setup.bash').write_text('true\n')
            self.assertEqual(execute('auto').stdout.strip(), 'noetic:'+str(image))
            local = root/'build/install'
            local.mkdir()
            (local/'setup.bash').write_text('true\n')
            self.assertNotEqual(execute('auto').returncode, 0)
            self.assertNotEqual(execute('local').returncode, 0)
            (root/'build/.diff-exec-build-complete').touch()
            for mode in ('auto', 'local'):
                self.assertEqual(execute(mode).stdout.strip(), 'noetic:'+str(local))
            self.assertEqual(execute('prebuilt').stdout.strip(), 'noetic:'+str(image))
            (local/'setup.bash').write_text('exit 17\n')
            self.assertEqual(execute('auto').returncode, 17)

    def test_invalid_scene_rejected_before_launch(self):
        result=subprocess.run(['python3',str(ROOT/'simulation/scripts/launch.py'),'--scene','missing','--dry-run'],capture_output=True,text=True)
        self.assertNotEqual(result.returncode,0)

    def test_default_gui_keeps_backend_editor_opt_in(self):
        env = os.environ.copy()
        env.pop('UNITY_EDITOR_MODE', None)
        with tempfile.NamedTemporaryFile() as empty_config:
            for entry, args, component, with_unity in (
                ('start_diff_exec.sh', ['--env', 'unity'], 'all', False),
                ('start_simulation.sh', [], 'sim', False),
                ('start_simulation.sh', ['--with-unity'], 'sim', True),
            ):
                with self.subTest(entry=entry, args=args):
                    result = subprocess.run(
                        ['bash', ROOT/'scripts'/entry, *args, '--config', empty_config.name,
                         '--scene', 'office', '--dry-run'],
                        env=env, check=True, text=True, capture_output=True)
                    plan = json.loads(result.stdout)
                    self.assertEqual(plan['editor_mode'], 'gui')
                    self.assertEqual(plan['component'], component)
                    self.assertEqual(plan['with_unity'], with_unity)

    def test_backend_can_open_batch_editor_without_becoming_one_click_vln(self):
        result=subprocess.run(['bash',str(ROOT/'scripts/start_simulation.sh'),'--scene','office','--with-unity','--editor-mode','batch','--dry-run'],capture_output=True,text=True,check=True)
        plan=json.loads(result.stdout)
        self.assertEqual(plan['component'],'sim');self.assertTrue(plan['with_unity']);self.assertEqual(plan['editor_mode'],'batch')

    def test_editor_mode_controls_fault_recovery_in_backend_roslaunch(self):
        # Run the actual sim shell branch, replacing only ROS setup and roslaunch.
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            scripts = root/'simulation/scripts'
            scripts.mkdir(parents=True)
            shutil.copy2(ROOT/'simulation/scripts/run.sh', scripts)
            (scripts/'environment.sh').touch()
            (scripts/'sim2real.py').symlink_to(ROOT/'simulation/scripts/sim2real.py')
            (root/'simulation/config').symlink_to(ROOT/'simulation/config')
            roslaunch = root/'roslaunch'
            roslaunch.write_text('#!/bin/bash\nprintf "%s\\n" "$@"\n')
            roslaunch.chmod(0o755)
            args = SimpleNamespace(container='fixture', scene='office', master_port=11331, tcp_port=10031,
                                   install='local', model_url='http://localhost/v1', timeout=600)
            for profile in ('baseline', 'realistic'):
                for mode, expected in (('gui', 'true'), ('batch', 'false')):
                    with self.subTest(profile=profile, mode=mode):
                        args.profile, args.editor_mode = profile, mode
                        cmd = launch.Session(args).command('sim')
                        env = dict(cmd[i+1].split('=', 1) for i in range(cmd.index(args.container)) if cmd[i] == '-e')
                        self.assertEqual(env['SIM_AUTO_RECOVER_FAULT'], expected)
                        env['PATH'] = temp + os.pathsep + os.environ['PATH']
                        output = subprocess.check_output(cmd[cmd.index('bash'):], cwd=root, env=env, text=True)
                        flags = [arg for arg in output.splitlines() if arg.startswith('auto_recover_fault:=')]
                        self.assertEqual(flags, ['auto_recover_fault:=' + expected])


class MeshLaunchTests(unittest.TestCase):
    def session(self, *args):
        with patch.object(sys, 'argv', ['launch.py','--config','/dev/null',*args]), \
                patch.object(launch.Session, 'main', autospec=True) as main, \
                patch.dict(sys.modules, single_case=single_case):
            launch.main()
        return main.call_args.args[0]

    @staticmethod
    def environment(command):
        return dict(command[i+1].split('=',1) for i, value in enumerate(command) if value == '-e')

    def run_component(self, session, action, *flags):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            scripts = root/'simulation/scripts'
            scripts.mkdir(parents=True)
            shutil.copy2(ROOT/'simulation/scripts/run.sh', scripts)
            (scripts/'environment.sh').touch()
            (root/'simulation/config').symlink_to(ROOT/'simulation/config')
            health = root/'simulation/ros/diff_exec_unity_bridge/scripts/sensor_health.py'
            health.parent.mkdir(parents=True)
            health.write_text("import sys\nassert '--flight-ready' in sys.argv\n")
            roslaunch = root/'roslaunch'
            roslaunch.write_text('#!/bin/bash\nprintf "%s\\n" "$@"\n')
            roslaunch.chmod(0o755)
            env = self.environment(session.command(action))
            env['PATH'] = temp + os.pathsep + os.environ['PATH']
            return subprocess.check_output(['bash', scripts/'run.sh',action,*flags], cwd=root,
                                           env=env, text=True).splitlines()

    def test_mesh_and_gs_ids_reach_ros_and_match_unity(self):
        expected = {'office':'Office', 'neighborhood':'Neighborhood', 'timber_house':'TimberHouse',
                    'industrial_factory':'IndustrialFactory', 'logistics_warehouse':'LogisticsWarehouse',
                    'city_park':'CityPark', 'science_museum':'ScienceMuseum',
                    'scene63':'Scene63', 'scene55':'Scene55', 'scene58':'Scene58',
                    'scene14':'Scene14', 'scene39':'Scene39'}
        self.assertEqual(launch.SCENES, expected)
        catalog = (ROOT/'simulation/unity/Assets/DiffExecSimulation/DiffExecSceneCatalog.cs').read_text()
        for array, names in [('Ids',expected), ('Names',expected.values())]:
            items = catalog.split(array+' = {',1)[1].split('}',1)[0]
            self.assertEqual([s.strip().strip('"') for s in items.split(',')], list(names))
        for scene in expected:
            with self.subTest(scene=scene):
                args = self.run_component(self.session('--scene',scene), 'sim')
                self.assertIn('scene:='+scene, args)

    def test_pose_is_the_only_view_data_passed_to_sim(self):
        for flag, view, scene, xyz, yaw in (
            ('--warehouse-slot','C-01-2','logistics_warehouse',(-5.,-3.8,1.34),180.),
            ('--park-view','P01','city_park',(-6.,-21.25,1.35),90.),
            ('--museum-view','M01','science_museum',(0.,-14.25,1.35),90.),
        ):
            with self.subTest(view=view):
                session = self.session(flag, view)
                env = self.environment(session.command('sim'))
                self.assertNotIn('CASE_JSON', self.environment(session.command('vln')))
                episode = json.loads(env['CASE_JSON'])
                self.assertEqual(set(episode), {'scene','start'})
                self.assertEqual(episode['scene'], scene)
                self.assertEqual(set(episode['start']), {'position','yaw_deg'})
                self.assertEqual(set(episode['start']['position']), set('xyz'))
                self.assertEqual(episode['start']['yaw_deg'], yaw)
                args = self.run_component(session, 'sim')
                pose = dict(item.split(':=',1) for item in args if ':=' in item)
                for axis, value in zip('xyz',xyz):
                    self.assertAlmostEqual(float(pose['init_'+axis]), value)
                self.assertAlmostEqual(float(pose['init_yaw']), math.radians(yaw))

    def test_view_selection_is_exclusive(self):
        for flags in (['--park-view','P01','--museum-view','M01'],
                      ['--warehouse-slot','C-01-2','--case','office_029'],
                      ['--museum-view','M01','--scene','city_park'],
                      ['--park-view','P01','--case','office_029'],
                      ['--scene','office','--pedestrians','on'],
                      ['--output_mode','bad']):
            with self.subTest(flags=flags), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.session(*flags)
        for flag in ('--park-view','--museum-view','--warehouse-slot'):
            with self.assertRaises(ValueError):
                self.session(flag, 'missing')

    def test_park_people_and_incremental_install(self):
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp)
            session = self.session('--park-view','P01')
            session.editor_output = project
            session.configure_park(project)
            setting = project/'park-pedestrians.txt'
            self.assertEqual(setting.read_text(), 'off')
            self.assertEqual(self.session('--scene','city_park').a.pedestrians, 'on')
            session = self.session('--park-view','P01','--pedestrians','on')
            session.editor_output = project
            with self.assertRaisesRegex(RuntimeError,'DiffExecParkPeople.prefab'):
                session.configure_park(project)
            for name in ('Scenes/MainScene.unity','Scenes/Office.unity','Scenes/Neighborhood.unity',
                         'Resources/DiffExecParkPeople.prefab','DiffExecSimulation/DiffExecMeshBridge.cs'):
                path = project/'Assets'/name
                path.parent.mkdir(parents=True,exist_ok=True)
                path.touch()
            with self.assertRaisesRegex(RuntimeError,'DiffExecParkPeople.cs'):
                session.configure_park(project)
            dest = project/'Assets/DiffExecSimulation'
            meta = dest/'DiffExecParkPeople.cs.meta'
            meta.write_text('guid: existing')
            subprocess.run([sys.executable,ROOT/'simulation/scripts/install_unity.py',
                            '--project',project,'--update-sensors'], check=True, capture_output=True)
            self.assertEqual(meta.read_text(), 'guid: existing')
            for name in ('DiffExecParkPeople.cs','DiffExecSceneCatalog.cs','Resources/DiffExecDepth.shader'):
                self.assertEqual((dest/name).read_bytes(),
                                 (ROOT/'simulation/unity/Assets/DiffExecSimulation'/name).read_bytes())
            session.configure_park(project)
            self.assertEqual(setting.read_text(), 'on')

    def test_output_mode_and_case_reach_vln_without_changing_backend(self):
        with patch.dict(os.environ, OUTPUT_MODE='3d'):
            session = self.session('--master-port','11341','--tcp-port','10041','--seed','157')
            env = self.environment(session.command('vln'))
            self.assertEqual((env['OUTPUT_MODE'],env['TCP_PORT'],env['SIM_SEED']), ('3d','10041','157'))
            self.assertEqual(env['ROS_MASTER_URI'], 'http://127.0.0.1:11341')
            self.assertNotIn('OUTPUT_MODE', self.environment(session.command('sim')))
            self.assertIn('output_mode:=3d', self.run_component(session, 'vln'))
            self.assertIn('output_mode:=2d', self.run_component(session, 'vln','--output_mode=2d'))
            self.assertEqual(self.session('--output-mode','2d').a.output_mode,'2d')
        launch_xml = ET.parse(ROOT/'simulation/ros/diff_exec_unity_bridge/launch/exec.launch')
        self.assertEqual(launch_xml.find(".//node[@type='diff_exec_fsm']/param[@name='output_mode']").get('value'),
                         '$(arg output_mode)')
        case = self.session('--case','office_029','--editor-mode','batch','--output_mode','3d')
        spec = importlib.util.spec_from_file_location('case_runner',ROOT/'simulation/examples/run.py')
        runner_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner_module)
        case.a.container = case.container
        runner = runner_module.Runner(case.a)
        with tempfile.TemporaryDirectory() as temp, patch.object(subprocess,'Popen') as popen:
            runner.launch('vln', single_case.selected(case.a.case), Path(temp))
            for handle in runner.handles:
                handle.close()
            self.assertEqual(self.environment(popen.call_args.args[0])['OUTPUT_MODE'], '3d')


class UnityProjectLockTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = self.root/'测试 工程'
        (self.project/'Assets/Scenes').mkdir(parents=True)
        for scene in ('MainScene','Office'):
            (self.project/f'Assets/Scenes/{scene}.unity').touch()
        self.lock = self.project/'Temp/UnityLockfile'
        self.lock.parent.mkdir()
        editor = self.root/'Unity'
        editor.touch()
        with patch.object(launch, 'ROOT', self.root):
            self.session = launch.Session(SimpleNamespace(container='fixture', project=str(self.project),
                editor=str(editor), editor_mode='gui', scene='office', tcp_port=10000))
        self.session.editor_output.mkdir(parents=True)

    def host_process(self, name, *args):
        # Give a real, short-lived process the desired argv[0]. Closing stdin ends it.
        return subprocess.Popen([str(self.root/name), '-B', '-c', 'import sys; sys.stdin.read()', *args],
                                executable=sys.executable, cwd=self.root, stdin=subprocess.PIPE)

    def stop_cli(self):
        args = ['launch.py', '--stop', '--config', '/dev/null', '--container', self.session.container,
                '--unity-project', str(self.project)]
        with patch.object(launch, 'ROOT', self.root), patch.object(sys, 'argv', args):
            launch.main()

    def test_graphics_api_follows_scene_and_not_output_mode(self):
        self.session.a.editor_mode = 'batch'
        for scene, mode, api in [('office', '3d', 'glcore'), ('scene58', '2d', 'vulkan')]:
            self.session.a.scene = scene
            self.session.a.output_mode = mode
            (self.project/'Assets/Scenes'/(launch.SCENES[scene]+'.unity')).touch()
            with self.subTest(scene=scene), patch.object(self.session, 'active', return_value=None), \
                    patch.object(subprocess, 'Popen', return_value=Mock(pid=os.getpid())) as start, \
                    patch.object(self.session, 'wait_editor'):
                self.session.ensure_editor()
                self.assertIn('-force-'+api, start.call_args.args[0])
                self.assertIn(scene, start.call_args.args[0])
                self.assertIn('-diffVlnTcpPort', start.call_args.args[0])
        self.session.a.scene = 'office'
        with self.assertRaisesRegex(RuntimeError, 'Graphics API changed'):
            self.session.ensure_editor()

    def test_nvidia_gui_mesh_uses_vulkan(self):
        original = Path.is_file
        def is_file(path):
            return path.name == 'nvidia_icd.json' or original(path)
        exists = Path.exists
        with patch.object(Path, 'is_file', is_file), \
                patch.object(Path, 'exists', lambda path: path == Path('/dev/nvidia0') or exists(path)), \
                patch.object(self.session, 'active', return_value=None), \
                patch.object(subprocess, 'Popen', return_value=Mock(pid=os.getpid())) as start, \
                patch.object(self.session, 'wait_editor'):
            self.session.ensure_editor()
            self.assertIn('-force-vulkan', start.call_args.args[0])

    def test_shutdown_attempts_editor_and_model_after_ros_error(self):
        with patch.object(self.session, 'stop_component', side_effect=[None, RuntimeError('slow')]), \
                patch.object(self.session, 'stop_editor') as editor, \
                patch.object(self.session, 'stop_model') as model:
            with self.assertRaisesRegex(RuntimeError, 'sim: slow'):
                self.session.stop_all()
            editor.assert_called_once()
            model.assert_called_once()

    def test_external_editor_blocks_even_before_lock_and_survives_stop(self):
        alias = self.root/'工程 link'
        alias.symlink_to(self.project)
        with self.host_process('Unity', '-projectPath', alias.name) as editor, \
                patch.object(subprocess, 'Popen') as start, patch.object(launch.Session, 'editor') as command, \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            for has_lock in (False, True):
                if has_lock:
                    self.lock.write_text('external')
                with self.assertRaisesRegex(RuntimeError, f'Project already open.*{editor.pid}'):
                    self.session.ensure_editor()
            self.stop_cli()
            self.assertIsNone(editor.poll())
            # The same PID in a stale record must not grant ownership of a new Editor.
            launch.save(self.session.directory/'editor.json', {
                'pid': editor.pid, 'start_ticks': 'old', 'mode': 'gui', 'project': str(self.project)})
            self.stop_cli()
            self.assertIsNone(editor.poll())
            self.assertEqual(self.lock.read_text(), 'external')
            command.assert_not_called()
            start.assert_not_called()

    def test_orphan_removed_before_launch_despite_other_project_and_compiler(self):
        other = self.root/'测试 工程-other'
        other.mkdir()
        self.lock.touch()
        log = io.StringIO()
        with self.host_process('Unity', '-projectPath', other, '-logFile', self.project/'log'), \
                self.host_process('DataHub/Unity/Editor/Data/dotnet', 'VBCSCompiler.dll', '-projectPath', self.project), \
                patch.object(subprocess, 'Popen', return_value=Mock(pid=os.getpid())) as start, \
                patch.object(self.session, 'wait_editor') as wait, redirect_stdout(log):
            self.session.ensure_editor()
        self.assertFalse(self.lock.exists())
        self.assertIn(str(self.lock), log.getvalue())
        self.assertLess(log.getvalue().index('已清理'), log.getvalue().index('Opening Unity'))
        start.assert_called_once()
        wait.assert_called_once_with(True, start.return_value)

    def test_kernel_lock_alone_protects_project_on_start_and_stop(self):
        self.lock.touch()
        owner = """import fcntl, sys
with open(sys.argv[1], 'r+b') as handle:
    getattr(fcntl, sys.argv[2])(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    print('ready', flush=True)
    sys.stdin.read()
"""
        for kind in ('flock', 'lockf'):
            with self.subTest(kind=kind), subprocess.Popen(
                    [sys.executable, '-B', '-c', owner, self.lock, kind],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as holder:
                self.assertEqual(holder.stdout.readline().strip(), 'ready')
                with self.assertRaisesRegex(RuntimeError, 'Project already open'):
                    self.session.ensure_editor()
                with redirect_stderr(io.StringIO()):
                    self.session.stop_editor()
                self.assertTrue(self.lock.is_file())
                self.assertIsNone(holder.poll())

    def test_unreadable_process_list_or_replaced_lock_is_not_an_orphan(self):
        self.lock.touch()
        with patch.object(launch, 'unity_editor_pid', side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                self.session.ensure_editor()
        self.assertTrue(self.lock.exists())

        def replace_lock(project):
            replacement = project/'new-lock'
            replacement.write_text('new')
            replacement.replace(self.lock)

        with patch.object(launch, 'unity_editor_pid', side_effect=replace_lock):
            with self.assertRaisesRegex(RuntimeError, '工程锁已更换'):
                self.session.ensure_editor()
        self.assertEqual(self.lock.read_text(), 'new')

    def test_stop_does_not_follow_a_link_to_another_projects_temp(self):
        other = self.root/'other'
        self.lock.parent.rename(other)
        self.lock.parent.symlink_to(other)
        (other/'UnityLockfile').touch()
        with redirect_stderr(io.StringIO()):
            self.session.stop_editor()
        self.assertTrue((other/'UnityLockfile').exists())

    def test_stop_quits_owned_gui_and_batch_editors(self):
        for mode in ('gui', 'batch'):
            with self.subTest(mode=mode), self.host_process('Unity') as editor, redirect_stdout(io.StringIO()) as log:
                self.session.a.editor_mode = mode
                with patch.object(subprocess, 'Popen', return_value=editor), patch.object(self.session, 'wait_editor'):
                    self.session.ensure_editor()
                self.lock.touch()

                def handle_command(action):
                    self.assertEqual(action, 'quit')
                    editor.stdin.close()

                # A separate --stop invocation must find the owner through editor.json.
                with patch.object(launch.Session, 'editor', side_effect=handle_command) as command:
                    self.stop_cli()
                    self.assertEqual(editor.poll(), 0)
                    self.stop_cli()
                command.assert_called_once_with('quit')
                self.assertFalse(self.lock.exists())
                self.assertNotIn('GUI 模式保留窗口', log.getvalue())

    def test_with_unity_interrupt_quits_gui_through_editor_command(self):
        session = self.session
        session.a.with_unity = True
        session.a.timeout = 1
        backend = Mock()
        backend.poll.return_value = None
        backend.wait.side_effect = KeyboardInterrupt
        session.children.append(('sim', backend, None))
        session.start_component = Mock(return_value=backend)
        session.port_in_use = Mock(return_value=True)
        session.health = Mock()
        with self.host_process('Unity') as editor, patch.object(subprocess, 'Popen', return_value=editor), \
                patch.object(session, 'wait_editor'), redirect_stdout(io.StringIO()):
            save = launch.save

            def consume_command(path, data):
                save(path, data)
                if path == session.editor_output/'editor-command.json':
                    self.assertEqual(json.loads(path.read_text())['action'], 'quit')
                    path.unlink()
                    editor.stdin.close()

            with patch.object(launch, 'save', side_effect=consume_command), self.assertRaises(KeyboardInterrupt):
                session.foreground('sim')
            self.assertEqual(editor.returncode, 0)
            self.assertIsNone(session.active('editor'))


if __name__=='__main__':unittest.main()

#!/usr/bin/env python3
"""Host entry for developer Unity sessions. Standard-library Python, no host ROS."""
import argparse
import csv
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'simulation/examples'))
from tcp_ports import DEFAULT_MASTER_PORT, DEFAULT_TCP_PORT, add_port_arguments, docker_port_args, listening

SCENES={'office':'Office','neighborhood':'Neighborhood','timber_house':'TimberHouse',
        'industrial_factory':'IndustrialFactory','logistics_warehouse':'LogisticsWarehouse',
        'city_park':'CityPark','science_museum':'ScienceMuseum'}
GS_SCENES = ('scene63', 'scene55', 'scene58', 'scene14', 'scene39')
SCENES.update({name: name.capitalize() for name in GS_SCENES})


def warehouse_start(slot):
    """Only the pose enters CASE_JSON, never inventory or reference answers."""
    with (ROOT/'simulation/warehouse/inventory.csv').open(encoding='utf-8-sig', newline='') as stream:
        row = next((r for r in csv.DictReader(stream) if r['location'] == slot), None)
    if row is None:
        raise ValueError(f'找不到货位 {slot}，请按 C-01-2 的格式指定编号')
    return {'position': {axis: float(row[axis+'_m']) for axis in 'xyz'}, 'yaw_deg': float(row['yaw_deg'])}


def landmark_start(scene, view_id):
    folder = {'city_park': 'park', 'science_museum': 'museum'}[scene]
    data = json.loads((ROOT/'simulation'/folder/'landmarks.json').read_text(encoding='utf-8'))
    row = next((r for r in data['views'] if r['id'] == view_id), None)
    if row is None:
        raise ValueError(f'{scene} 找不到观察位 {view_id}')
    return {'position': {axis: float(row['camera_ros'][axis]) for axis in 'xyz'}, 'yaw_deg': float(row['yaw_deg'])}


def read_config(path):
    result={}
    for number,line in enumerate(path.read_text().splitlines(),1):
        line=line.strip()
        if not line or line.startswith('#'):continue
        key,separator,value=line.partition('=')
        if not separator or not key.strip().replace('_','').isalnum():
            raise ValueError(f'{path}:{number}: expected KEY=value')
        value=value.strip()
        if len(value)>1 and value[0]==value[-1] and value[0] in ('"',"'"):value=value[1:-1]
        result[key.strip()]=value
    return result


def run(command,**kwargs):
    return subprocess.run(command,check=True,**kwargs)


def save(path,data):
    temp=path.with_suffix('.'+str(uuid.uuid4())+'.tmp')
    temp.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n');temp.replace(path)


def process_identity(pid):
    try:
        fields=Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()
        return None if fields[0]=='Z' else fields[19]
    except FileNotFoundError:return None


def unity_editor_pid(project):
    """Match the Editor executable and its project argument, never helper command lines."""
    for proc in Path('/proc').iterdir():
        if not proc.name.isdecimal():
            continue
        try:
            argv = os.fsdecode((proc/'cmdline').read_bytes()).split('\0')
            if os.path.basename(argv[0]) != 'Unity':
                continue
            for index, arg in enumerate(argv[1:], 1):
                option, sep, value = arg.partition('=')
                if option.lower() != '-projectpath':
                    continue
                if not sep:
                    value = argv[index + 1] if index + 1 < len(argv) else ''
                # Absolute paths override cwd. Relative paths belong to the Editor.
                if value and (proc/'cwd'/value).samefile(project):
                    return proc.name
        except (FileNotFoundError, ProcessLookupError):
            # Processes can exit during enumeration. Zombies have an empty cmdline.
            continue


class Session:
    port_in_use = staticmethod(listening)
    def __init__(self,args):
        self.a=args
        self.profile=getattr(args, 'profile', 'baseline')
        self.seed=getattr(args, 'seed', 42)
        self.calibration_hash = None
        if self.profile != 'baseline':
            self.calibration_hash = hashlib.sha256(
                b''.join((ROOT/'simulation/config'/name).read_bytes()
                         for name in ('sim2real.json','pbr_sources.json','pbr_lighting.json','detail_sources.json'))).hexdigest()
        identity=hashlib.sha256(str(ROOT).encode()).hexdigest()[:10]
        self.container=args.container or 'diff-exec-unity-'+identity
        if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]+',self.container):
            raise ValueError('Invalid Docker container name')
        self.directory=ROOT/'.simulation/sessions'/self.container
        self.editor_output=self.directory/'unity'
        self.editor_log=self.directory/'unity-editor.log'
        self.children=[]
    def exec_prefix(self):
        # docker exec otherwise inherits the ports from container creation.
        return ['docker', 'exec', *docker_port_args(self.a), '-e', 'SIMULATION_INSTALL='+self.a.install]
    def docker(self, *command, **kwargs):
        return run([*self.exec_prefix(), self.container, *command], **kwargs)
    def lock(self):
        self.directory.mkdir(parents=True,exist_ok=True)
        handle=(self.directory/'session.lock').open('a');fcntl.flock(handle,fcntl.LOCK_EX);return handle
    def active(self,name):
        file=self.directory/(name+'.json')
        if not file.exists():return None
        data=json.loads(file.read_text())
        if name in ('editor','model'):
            ticks = process_identity(data['pid'])
            return data if ticks is not None and ticks == data['start_ticks'] else None
        # Only a successful probe can report a missing registration/process.
        code = '''import json, pathlib, sys
record = pathlib.Path(sys.argv[1])
active = False
if record.exists():
    owner = json.loads(record.read_text())
    if owner['token'] != sys.argv[2]:
        raise SystemExit('Ownership token mismatch')
    stat = pathlib.Path('/proc') / str(owner['pid']) / 'stat'
    if stat.exists():
        fields = stat.read_text().rsplit(')', 1)[1].split()
        active = fields[0] != 'Z' and fields[19] == owner['start_ticks']
print(json.dumps(active))
'''
        result = self.docker('python3', '-c', code, data['remote'], data['token'],
                             text=True, stdout=subprocess.PIPE)
        return data if json.loads(result.stdout) else None
    def container_info(self):
        names = run(['docker', 'container', 'ls', '-a', '--format', '{{.Names}}'],
                    text=True, stdout=subprocess.PIPE).stdout.splitlines()
        if self.container not in names:
            return None
        result = run(['docker', 'container', 'inspect', self.container],
                     text=True, stdout=subprocess.PIPE)
        return json.loads(result.stdout)[0]
    def ensure_container(self):
        self.editor_output.mkdir(parents=True,exist_ok=True)
        run(['docker','info'],stdout=subprocess.DEVNULL)
        info = self.container_info()
        image = run(['docker', 'image', 'inspect', self.a.image], text=True, stdout=subprocess.PIPE)
        if info is not None:
            if (info['Config']['Labels'] or {}).get('diff-exec.checkout')!=str(ROOT):
                raise RuntimeError('Container belongs to another checkout; choose --container with a new name')
            mounted={v['Destination']:v for v in info['Mounts']}
            if mounted.get('/workspace',{}).get('Source')!=str(ROOT):raise RuntimeError('Unexpected workspace mount')
            if info['HostConfig']['NetworkMode']!='host':raise RuntimeError('Developer container requires host networking')
            if info['Config']['Image']!=self.a.image:raise RuntimeError('Container image differs from configuration; use a fresh --container')
            if json.loads(image.stdout)[0]['Id']!=info['Image']:
                raise RuntimeError('Image tag was rebuilt after this container was created; use a fresh --container to avoid old binaries')
            run(['docker','start',self.container],stdout=subprocess.DEVNULL)
            return
        run(['docker','run','-d','--init','--network','host','--name',self.container,
             '--label','diff-exec.checkout='+str(ROOT),'-e','ROS_IP=127.0.0.1',*docker_port_args(self.a),
             '-e','ROS_LOG_DIR=/logs/ros','--mount','type=bind,src='+str(ROOT)+',dst=/workspace',
             '-v',self.container+'-build:/build','-v',self.container+'-logs:/logs',self.a.image,'sleep','infinity'],stdout=subprocess.DEVNULL)
    def check_backend(self,data):
        if data['scene']!=self.a.scene:raise RuntimeError('Active scene is '+data['scene']+'; stop it before switching scenes')
        if (data.get('master_port'), data.get('tcp_port')) != (self.a.master_port, self.a.tcp_port):
            raise RuntimeError('Active session ports differ. Match --master-port and --tcp-port or stop the session first.')
        if hasattr(self.a, 'profile') and (data.get('profile','baseline'), data.get('seed',42)) != (self.profile,self.seed):
            raise RuntimeError('Active simulation profile or seed differs; match --profile and --seed')
        if self.calibration_hash and data.get('calibration_hash') != self.calibration_hash:
            raise RuntimeError('Calibration changed; restart the simulation before attaching the vln component')
    def command(self,action):
        command=[*self.exec_prefix(),'-e','SIM_PROFILE='+self.profile,'-e','SIM_SEED='+str(self.seed),
                 '-e','SCENE='+self.a.scene,'-e','MODEL_URL='+self.a.model_url,
                 '-e','READY_TIMEOUT='+str(self.a.timeout),self.container,
                 '/usr/local/bin/diff-exec-entrypoint','bash','simulation/scripts/run.sh',action]
        if action=='sim':
            recover = 'true' if getattr(self.a, 'editor_mode', None) == 'gui' else 'false'
            command[2:2]=['-e','SIM_AUTO_RECOVER_FAULT='+recover]
            if getattr(self.a, 'start_pose', None):
                episode = {'scene': self.a.scene, 'start': self.a.start_pose}
                command[2:2]=['-e','CASE_JSON='+json.dumps(episode, allow_nan=False)]
        if action=='vln':
            command[2:2]=['-e','OUTPUT_MODE='+getattr(self.a, 'output_mode', '2d')]
        if action=='terminal':
            if self.a.component=='all':
                command[2:2]=['-e','DIFF_EXEC_MANAGED_SESSION=1']
            if self.a.debug:command.append('--debug')
        return command
    def start_component(self,action):
        with self.lock():
            old=self.active(action)
            if old:self.check_backend(old);raise RuntimeError(action+' already running; see --status')
            if action=='sim':
                if self.active('vln'):raise RuntimeError('Stop the existing vln component before restarting the backend')
                for port in (self.a.master_port, self.a.tcp_port):
                    if self.port_in_use(port):
                        raise RuntimeError(f'Port {port} already occupied; no existing process was stopped')
            else:
                backend=self.active('sim')
                if not backend:raise RuntimeError('Start scripts/start_simulation.sh first')
                self.check_backend(backend)
            token=uuid.uuid4().hex;remote='/tmp/diff-exec-'+token+'.json'
            # The supervisor stays alive for the session and forwards signals to
            # its own process group. No global ROS node names or pkill patterns.
            supervisor='''import json,os,pathlib,signal,subprocess,sys
p=pathlib.Path(sys.argv[1]); token=sys.argv[2]
child=subprocess.Popen(sys.argv[3:],start_new_session=True)
ticks=pathlib.Path('/proc/'+str(child.pid)+'/stat').read_text().rsplit(')',1)[1].split()[19]
tmp=p.with_suffix('.tmp')
tmp.write_text(json.dumps({'pid':child.pid,'start_ticks':ticks,'token':token}))
tmp.replace(p)
def stop(*_):
 if child.poll() is None:os.killpg(child.pid,signal.SIGINT)
signal.signal(signal.SIGINT,stop);signal.signal(signal.SIGTERM,stop)
try:sys.exit(child.wait())
finally:p.unlink(missing_ok=True)
'''
            command=self.command(action);index=command.index('/usr/local/bin/diff-exec-entrypoint')
            command=command[:index+1]+['python3','-c',supervisor,remote,token]+command[index+1:]
            handle=(self.directory/(action+'.log')).open('w')
            process=subprocess.Popen(command,stdout=handle,stderr=subprocess.STDOUT,start_new_session=True)
            data={'profile':self.profile,'seed':self.seed,'calibration_hash':self.calibration_hash,
                  'scene':self.a.scene,'container':self.container,'remote':remote,'token':token,
                  'master_port':self.a.master_port,'tcp_port':self.a.tcp_port,
                  'host_pid':process.pid,'host_start_ticks':process_identity(process.pid),'log':str(self.directory/(action+'.log'))}
            save(self.directory/(action+'.json'),data);self.children.append((action,process,handle))
        print(action+' starting; log: '+data['log'],flush=True)
        end=time.monotonic()+15
        while time.monotonic()<end:
            if process.poll() is not None:raise RuntimeError(action+' exited; inspect '+data['log'])
            if self.active(action):return process
            time.sleep(.1)
        raise RuntimeError(action+' failed to register ownership')
    def stop_component(self,name):
        with self.lock():
            data=self.active(name)
            if data:
                code='''import json,pathlib,os,signal,sys,time
p=pathlib.Path(sys.argv[1]);d=json.loads(p.read_text());stat=pathlib.Path('/proc/'+str(d['pid'])+'/stat')
def same():
 try: fields=stat.read_text().rsplit(')',1)[1].split()
 except FileNotFoundError: return False
 return fields[0]!='Z' and fields[19]==d['start_ticks']
if d['token']!=sys.argv[2]:raise SystemExit('Ownership token mismatch')
if same():os.killpg(d['pid'],signal.SIGINT)
# roslaunch waits for SIGINT and SIGTERM before escalating its own children.
end=time.monotonic()+35
while same() and time.monotonic()<end:time.sleep(.1)
if same():raise SystemExit('Owned process did not exit; inspect logs before retrying')
'''
                self.docker('python3','-c',code,data['remote'],data['token'])
            (self.directory/(name+'.json')).unlink(missing_ok=True)
    def model_ready(self):
        url=self.a.model_url.rstrip('/');url=url[:-3] if url.endswith('/v1') else url
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(url+'/health',timeout=2) as response:
                if response.status != 200:
                    raise RuntimeError(f'{url}/health returned HTTP {response.status}')
                return True
        except urllib.error.URLError as error:
            # Only an unbound port permits starting the configured model.
            # An owned server can signal HTTP 503 while loading its weights.
            loading = (hasattr(self, 'model_process') and
                       isinstance(error, urllib.error.HTTPError) and error.code == 503)
            if not loading and not isinstance(error.reason, ConnectionRefusedError):
                raise
            print(f'{url}/health: {error}', file=sys.stderr)
            return False
    def ensure_model(self,allow_start=False):
        if self.model_ready():print('Model ready; existing service reused',flush=True);return
        if not allow_start or not self.a.model_script:raise RuntimeError('Model unavailable at '+self.a.model_url+'; start it first or configure MODEL_START_SCRIPT')
        if self.active('model'):raise RuntimeError('Owned model is still starting or unhealthy; inspect model.log')
        path=Path(self.a.model_script).expanduser().resolve()
        if not path.is_file():raise RuntimeError('MODEL_START_SCRIPT does not exist: '+str(path))
        with (self.directory/'model.log').open('w') as handle:
            process=subprocess.Popen(['bash',str(path)],stdout=handle,stderr=subprocess.STDOUT,start_new_session=True)
        save(self.directory/'model.json',{'pid':process.pid,'start_ticks':process_identity(process.pid)})
        self.model_process=process
        self.wait(self.model_ready,'model health',process)
    def wait(self,predicate,label,process=None):
        end=time.monotonic()+self.a.timeout
        while time.monotonic()<end:
            if process and process.poll() is not None:
                raise RuntimeError(f'{label} process exited with code {process.returncode}; see {self.directory}')
            if predicate():return
            time.sleep(.2)
        raise RuntimeError('Timed out waiting for '+label+'; see '+str(self.directory))
    def editor(self,action):
        command=self.editor_output/'editor-command.json'
        if command.exists():raise RuntimeError('Another Unity command is pending')
        identity=uuid.uuid4().hex;save(command,{'id':identity,'action':action,'scene':self.a.scene})
        def done():
            if action=='quit' and not self.active('editor'):return True
            return self.editor_log.exists() and 'DIFF_EXEC_COMMAND_DONE id='+identity+' action=' in self.editor_log.read_text()
        self.wait(done,'Unity '+action)

    @staticmethod
    def check_project_lock(project, *, cleanup=False):
        """Reject a busy project. Report the orphan path or remove it on request."""
        lock = project/'Temp/UnityLockfile'
        busy = 'Project already open outside this launcher; close that Editor or use step-by-step launch'
        # Keep the original inode open across the process scan, even if the path is replaced.
        try:
            if not stat.S_ISREG(lock.lstat().st_mode) or lock.parent.is_symlink():
                raise RuntimeError(f'无法安全检查工程锁 {lock}')
            fd = os.open(lock, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            fd = None
        try:
            pid = unity_editor_pid(project)
            if pid:
                raise RuntimeError(f'{busy} (PID {pid})')
            if fd is not None:
                # Linux Unity uses flock. Also respect POSIX locks and hold both through unlink.
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as error:
                    raise RuntimeError(f'{busy} ({lock})') from error
            try:
                current = lock.lstat()
            except FileNotFoundError:
                return
            if fd is None or not os.path.samestat(os.fstat(fd), current):
                raise RuntimeError(f'检查期间工程锁已更换，请重试 {lock}')
            if not cleanup:
                return lock
            lock.unlink()
            print(f'已清理无主的 Unity 残留工程锁 {lock}', flush=True)
        finally:
            if fd is not None:
                os.close(fd)

    def configure_park(self, project):
        if self.a.scene != 'city_park':
            return
        if self.a.pedestrians == 'on':
            for name in ('Resources/DiffExecParkPeople.prefab', 'DiffExecSimulation/DiffExecParkPeople.cs'):
                resource = project/'Assets'/name
                if not resource.is_file():
                    raise RuntimeError(f'启用行人需要 {resource}')
        (self.editor_output/'park-pedestrians.txt').write_text(self.a.pedestrians)

    def ensure_editor(self):
        # Linux OpenGL can throttle the unfocused Game view to 1 Hz.
        nvidia_icd = Path('/usr/share/vulkan/icd.d/nvidia_icd.json')
        nvidia = nvidia_icd.is_file() and Path('/dev/nvidia0').exists()
        use_vulkan = self.a.scene in GS_SCENES or (self.a.editor_mode == 'gui' and nvidia)
        graphics_api = 'vulkan' if use_vulkan else 'glcore'
        existing=self.active('editor')
        if existing:
            if (existing.get('profile','baseline'),existing.get('seed',42)) != (self.profile,self.seed):
                raise RuntimeError('Owned Editor uses a different sensor profile or seed; close it before changing either')
            if self.calibration_hash and existing.get('calibration_hash') != self.calibration_hash:
                raise RuntimeError('Calibration changed; close this Editor before starting a new session')
            if existing.get('tcp_port') != self.a.tcp_port:
                raise RuntimeError('Owned Editor uses another TCP port; close it before changing --tcp-port')
            if existing['mode']!=self.a.editor_mode:
                raise RuntimeError('Owned Editor uses another mode; close it before changing --editor-mode')
            if self.a.project and existing['project']!=str(Path(self.a.project).expanduser().resolve()):
                raise RuntimeError('Owned Editor uses another project; close it before changing UNITY_PROJECT')
            if existing.get('graphics_api', 'glcore') != graphics_api:
                raise RuntimeError('Graphics API changed. Stop the current Editor before switching between Mesh and 3DGS.')
            self.editor('stop');self.wait_editor(False)
            self.configure_park(Path(existing['project']))
            self.editor('open');self.wait_editor(True);return
        project=Path(self.a.project).expanduser().resolve() if self.a.project else None
        binary=Path(self.a.editor).expanduser() if self.a.editor else None
        for name in ('MainScene', SCENES[self.a.scene]):
            if not project or not (project/'Assets/Scenes'/(name+'.unity')).is_file():
                raise RuntimeError(f'Missing {name}.unity. Set UNITY_PROJECT to a project containing this scene')
        if not binary or not binary.is_file():raise RuntimeError('Set UNITY_EDITOR to Editor/Unity')
        self.check_project_lock(project, cleanup=True)
        self.configure_park(project)
        for filename in ('runtime-status.json','editor-command.json'):(self.editor_output/filename).unlink(missing_ok=True)
        command=[str(binary),'-projectPath',str(project),'-force-'+graphics_api,'-executeMethod','DiffExecIntegration.Run',
                 '-diffVlnScene',self.a.scene,'-diffVlnTcpPort',str(self.a.tcp_port),
                 '-diffVlnOutput',str(self.editor_output),'-logFile',str(self.editor_log)]
        if self.profile != 'baseline':
            from sim2real import parameters
            calibration = parameters()
            src=ROOT/'simulation/unity/Assets/DiffExecSimulation'
            from install_unity import RUNTIME_FILES
            for name in RUNTIME_FILES:
                installed=project/'Assets/DiffExecSimulation'/name
                if not installed.is_file() or installed.read_bytes() != (src/name).read_bytes():
                    raise RuntimeError('Update the Unity integration with install_unity.py --update-sensors: '+name)
            if calibration['pbr']:
                from prepare_pbr import prepare
                calibration.update(prepare(self.a.scene))
            settings=self.editor_output/'sensors.json'
            save(settings,dict(calibration,profile=self.profile,seed=self.seed))
            command.extend(['-diffVlnSensors',str(settings)])
        if self.a.editor_mode=='batch':command.insert(1,'-batchmode')
        editor_env = os.environ.copy()
        if use_vulkan and nvidia:
            editor_env.setdefault('VK_ICD_FILENAMES', str(nvidia_icd))
            editor_env.setdefault('__NV_PRIME_RENDER_OFFLOAD', '1')
        process=subprocess.Popen(command,start_new_session=True,env=editor_env)
        print('Opening Unity '+self.a.scene+' ('+self.a.editor_mode+'); first import may take minutes. Log: '+str(self.editor_log),flush=True)
        self.editor_process=process
        save(self.directory/'editor.json',{'pid':process.pid,'start_ticks':process_identity(process.pid),
                                           'profile':self.profile,'seed':self.seed,'calibration_hash':self.calibration_hash,
                                           'graphics_api':graphics_api,
                                           'project':str(project),'mode':self.a.editor_mode,'tcp_port':self.a.tcp_port})
        self.wait_editor(True,process)
    def wait_editor(self,playing,process=None):
        status = self.editor_output/'runtime-status.json'
        retried = False
        def ready():
            nonlocal retried
            try:
                content = status.read_text()
            except FileNotFoundError:
                return False
            # Unity writes in place. Retry a possibly truncated object once,
            # but report malformed or persistently invalid status immediately.
            try:
                state = json.loads(content)
            except json.JSONDecodeError:
                if retried or (content.strip() and not content.lstrip().startswith('{')):
                    raise
                retried = True
                return False
            retried = False
            return state['playing']==playing and (not playing or SCENES[self.a.scene] in state['scenes'])
        self.wait(ready,'Unity '+('Play' if playing else 'stop'),process)
    def health(self):
        backend=self.active('sim')
        if not backend:raise RuntimeError('No backend owned by this checkout; start start_simulation.sh first')
        self.check_backend(backend)
        run(self.command('check'))
    def wait_vln(self,process):
        log=self.directory/'vln.log'
        self.wait(lambda:log.exists() and 'Initialization complete' in log.read_text(),'VLN initialization',process)
    def foreground(self,action):
        if action=='vln':self.ensure_model();self.health()
        try:
            process=self.start_component(action)
            if action=='sim':
                self.wait(lambda:self.port_in_use(self.a.tcp_port),'Endpoint listener',process)
                if self.a.with_unity:self.ensure_editor();self.health()
            if action=='vln':self.wait_vln(process)
            print('READY: '+action+'. Ctrl+C stops this owned component.',flush=True)
            result=process.wait()
            if result:raise RuntimeError(action+' exited with code '+str(result))
        finally:
            if any(name==action for name,_,_ in self.children):
                self.stop_component(action)
                if action=='sim' and self.a.with_unity:self.stop_editor()
    def terminal(self):
        vln=self.active('vln')
        if not vln:raise RuntimeError('Start the vln component first')
        self.check_backend(vln)
        command=self.command('terminal');command.insert(2,'-it' if sys.stdin.isatty() else '-i')
        run(command)
    def stop_editor(self):
        project = getattr(self.a, 'project', None)
        # --stop and the foreground session's finally can both reach this point.
        with self.lock():
            editor = self.active('editor')
            if editor:
                self.editor('quit')
                self.wait(lambda: not self.active('editor'), 'Unity Editor exit')
                project = editor.get('project') or project
            elif not project and (self.directory/'editor.json').is_file():
                # A crashed Editor may have been started with a one-off --unity-project.
                project = json.loads((self.directory/'editor.json').read_text()).get('project')
            if hasattr(self, 'editor_process'):
                self.editor_process.poll()
            if project:
                try:
                    self.check_project_lock(Path(project).expanduser().resolve(), cleanup=True)
                except (OSError, RuntimeError) as error:
                    print(f'跳过 Unity 工程锁清理。{error}', file=sys.stderr, flush=True)
    def stop_all(self):
        errors = []
        for name, stop in (('vln', lambda: self.stop_component('vln')),
                           ('sim', lambda: self.stop_component('sim')),
                           ('editor', self.stop_editor), ('model', self.stop_model)):
            try:
                stop()
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                errors.append(f'{name}: {error}')
        if errors:
            raise RuntimeError('Cleanup failed: ' + ' / '.join(errors))
        if hasattr(self, 'model_process') and not self.active('model'):
            self.model_process.poll()
        print('本次管理的组件已退出。仅关闭本会话启动的 Unity Editor，保留外部 Editor、外部模型、容器和卷。',flush=True)
    def stop_model(self):
        data=self.active('model')
        if data:
            os.killpg(data['pid'],signal.SIGINT)
            self.wait(lambda:not self.active('model'),'model exit')
            (self.directory/'model.json').unlink(missing_ok=True)
    def main(self):
        if self.a.case:
            from single_case import run_single
            return run_single(self)
        if self.a.doctor:
            from preflight import inspect_session
            inspect_session(self, SCENES[self.a.scene])
            return
        if self.a.export_logs:
            from preflight import export_logs
            export_logs(self, self.a.export_logs)
            return
        if self.a.reset_fault:
            backend=self.active('sim')
            if not backend:raise RuntimeError('当前配置没有运行中的仿真后端。')
            self.check_backend(backend)
            self.health()
            result=self.docker('/usr/local/bin/diff-exec-entrypoint','rosservice','call',
                               '/simulation/reset_fault', text=True, stdout=subprocess.PIPE,timeout=12)
            print(result.stdout)
            if 'success: true' not in result.stdout.lower():raise RuntimeError('复位被拒绝，检查反馈并显式 /stop，等待旧指令流停止。')
            return
        if self.a.dry_run:
            print(json.dumps({'component':self.a.component,'profile':self.profile,'seed':self.seed,'scene':self.a.scene,'image':self.a.image,'container':self.container,
                             'master_port':self.a.master_port,'tcp_port':self.a.tcp_port,
                             'install':self.a.install,'model_url':self.a.model_url,'project':self.a.project,'editor':self.a.editor,
                             'editor_mode':self.a.editor_mode,'with_unity':self.a.with_unity,
                             'output_mode':self.a.output_mode,'warehouse_slot':self.a.warehouse_slot,
                             'park_view':self.a.park_view,'museum_view':self.a.museum_view,
                             'pedestrians':self.a.pedestrians,'start':self.a.start_pose},ensure_ascii=False,indent=2));return
        if self.a.status:
            status={'container':self.container}
            for k in ('sim','vln','editor','model'):
                data=self.active(k)
                status[k]=(data.get('scene') or 'running') if data else None
                if data and k in ('sim', 'vln'):
                    status.update(master_port=data.get('master_port'), tcp_port=data.get('tcp_port'),
                                  profile=data.get('profile','baseline'),seed=data.get('seed',42))
            print(json.dumps(status,ensure_ascii=False,indent=2));return
        if self.a.stop:self.stop_all();return
        self.ensure_container()
        if self.a.component=='build':
            if self.active('sim') or self.active('vln'):raise RuntimeError('Stop sim and vln before rebuilding their install')
            self.docker('bash','simulation/scripts/build.sh')
            print('Build completed. auto now selects /build/install; restart sim and vln.');return
        if self.a.component=='check':self.health();return
        if self.a.component=='terminal':self.terminal();return
        if self.a.component!='all':self.foreground(self.a.component);return
        if self.active('sim') or self.active('vln'):raise RuntimeError('An owned stack is active; stop it or use step-by-step launch')
        try:
            self.ensure_model(allow_start=True)
            sim=self.start_component('sim')
            self.wait(lambda:self.port_in_use(self.a.tcp_port),'Endpoint listener',sim)
            self.ensure_editor();self.health()
            vln=self.start_component('vln');self.wait_vln(vln)
            print('All components ready. Opening interactive terminal.',flush=True)
            self.terminal()
        finally:self.stop_all()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--env',choices=['unity'],default='unity')
    p.add_argument('--scene',choices=list(SCENES));p.add_argument('--component',choices=['all','sim','check','vln','terminal','build'],default='all')
    p.add_argument('--profile', choices=['baseline','realistic','randomized'], default='baseline')
    p.add_argument('--seed', type=int, default=42)
    p.add_argument('--terminal',action='store_true');p.add_argument('--debug',action='store_true')
    p.add_argument('--config',type=Path)
    add_port_arguments(p, master_port=None, tcp_port=None)
    p.add_argument('--image');p.add_argument('--container');p.add_argument('--install',choices=['auto','prebuilt','local'])
    p.add_argument('--model-url');p.add_argument('--unity-project',dest='project');p.add_argument('--unity-editor',dest='editor')
    p.add_argument('--editor-mode',choices=['batch','gui']);p.add_argument('--with-unity',action='store_true',help='Open Unity with the step-by-step simulation backend')
    p.add_argument('--mode',choices=['local','server'],default='local',help='Unity uses direct MODEL_URL; server SSH mode is not used')
    p.add_argument('--output-mode','--output_mode',choices=['2d','3d'],help='2d bounding box or 3d indexed waypoint')
    start = p.add_mutually_exclusive_group()
    start.add_argument('--warehouse-slot', metavar='ID', help='Start facing a warehouse slot, e.g. C-01-2')
    start.add_argument('--park-view', metavar='ID', help='Start at a city park viewpoint, P01 to P16')
    start.add_argument('--museum-view', metavar='ID', help='Start at a science museum viewpoint, M01 to M13')
    p.add_argument('--pedestrians', choices=['on','off'], help='Enable or disable city park pedestrians')
    p.add_argument('--timeout',type=int)
    actions=p.add_mutually_exclusive_group()
    actions.add_argument('--dry-run',action='store_true',help='Display plan only')
    actions.add_argument('--case', metavar='ID', help='Run one fixed example and score it')
    p.add_argument('--results',type=Path,help='Parent folder for single-case results')
    actions.add_argument('--doctor',action='store_true',help='Check prerequisites without starting a session')
    actions.add_argument('--status',action='store_true')
    actions.add_argument('--stop',action='store_true')
    actions.add_argument('--reset-fault',action='store_true',help='Only after STOP, fresh feedback and idle planner')
    actions.add_argument('--export-logs',type=Path,metavar='DIRECTORY')
    a=p.parse_args()
    if not 0 <= a.seed < 2**31:
        p.error('--seed must be in [0, 2147483647]')
    default_config = ROOT/'docker/.env.unity'
    config = read_config(a.config or default_config) if a.config or default_config.exists() else {}
    if a.mode=='server':raise ValueError('Unity connects directly to --model-url; SSH model tunnels belong to the original hardware entry')
    def choose(value,key,default=''):return value if value is not None else os.environ.get(key,config.get(key,default))
    a.output_mode = choose(a.output_mode, 'OUTPUT_MODE', '2d')
    if a.output_mode not in ('2d','3d'):
        p.error('OUTPUT_MODE must be 2d or 3d')
    a.master_port = int(choose(a.master_port, 'ROS_MASTER_PORT', DEFAULT_MASTER_PORT))
    a.tcp_port = int(choose(a.tcp_port, 'TCP_PORT', DEFAULT_TCP_PORT))
    if not (1 <= a.master_port <= 65535 and 1 <= a.tcp_port <= 65535) or a.master_port == a.tcp_port:
        p.error('--master-port and --tcp-port must be distinct ports in the range 1..65535')
    if a.results and not a.case:
        p.error('--results 仅用于 --case')
    a.start_pose = None
    for key, scene in (('warehouse_slot','logistics_warehouse'), ('park_view','city_park'),
                       ('museum_view','science_museum')):
        view = getattr(a, key)
        if view is None:
            continue
        if a.case or a.terminal or a.component not in ('all','sim') or a.scene not in (None,scene):
            p.error(f"--{key.replace('_','-')} 仅用于 {scene} 的一键启动或仿真后端，不能与 --case 同用")
        a.scene = scene
        a.start_pose = warehouse_start(view) if key == 'warehouse_slot' else landmark_start(scene, view)
    if a.case:
        if a.component!='all' or a.terminal:
            p.error('--case 仅用于完整的一键入口')
        from single_case import selected
        a.scene=a.scene or selected(a.case)['scene']
    a.scene=choose(a.scene,'SCENE','office');a.image=choose(a.image,'SIMULATION_IMAGE','diff-exec-simulation:developer-v1.1-sim12')
    a.install=choose(a.install,'SIMULATION_INSTALL','auto');a.model_url=choose(a.model_url,'MODEL_URL','http://127.0.0.1:2231/v1')
    a.project=choose(a.project,'UNITY_PROJECT');a.editor=choose(a.editor,'UNITY_EDITOR');a.model_script=choose(None,'MODEL_START_SCRIPT')
    a.editor_mode=choose(a.editor_mode,'UNITY_EDITOR_MODE','gui')
    a.timeout=int(choose(a.timeout,'READY_TIMEOUT','600'))
    if a.scene not in SCENES or a.install not in ('auto','prebuilt','local') or a.timeout<1:raise ValueError('Invalid scene, install mode or timeout')
    if a.terminal:a.component='terminal'
    if a.pedestrians is not None:
        if a.scene != 'city_park' or a.case or a.component not in ('all','sim'):
            p.error('--pedestrians 仅用于城市公园的一键启动或仿真后端')
        if a.component == 'sim' and not a.with_unity:
            p.error('分步设置 --pedestrians 时请使用 --with-unity 让启动器管理 Editor')
    elif a.scene == 'city_park':
        a.pedestrians = 'off' if a.park_view or a.case else 'on'
    if a.editor_mode not in ('gui','batch'):raise ValueError('Invalid UNITY_EDITOR_MODE')
    if a.with_unity and a.component!='sim':raise ValueError('--with-unity requires start_simulation.sh')
    if a.debug and a.component not in ('terminal','all'):raise ValueError('--debug requires --terminal or one-click mode')
    session=Session(a)
    try:session.main()
    finally:
        for name,process,handle in session.children:
            handle.close()
            result = process.wait(timeout=2)
            if result:
                raise RuntimeError(f'{name} exited with code {result}; see {handle.name}')


if __name__=='__main__':
    try:main()
    except KeyboardInterrupt:print('\nInterrupted',file=sys.stderr);sys.exit(130)
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as e:print('[unity-launch] '+str(e),file=sys.stderr);sys.exit(1)

#!/usr/bin/env python3
"""List, validate or replay fixed examples through the existing Docker/native stack."""
import argparse
import csv
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import signal
import subprocess
import tarfile
import time
import threading
import uuid
from corpus import load_case, validate_suite, score, point
from tcp_ports import add_port_arguments, docker_port_args, listening

ROOT=Path(__file__).resolve().parents[2]


class ClockMonitor:
    """Record real CLOCK_REALTIME steps without treating scheduler delays as steps."""
    def __init__(self):
        self.done=threading.Event();self.events=[];self.started=time.monotonic();self.thread=threading.Thread(target=self.loop,daemon=True)
    def loop(self):
        previous=None
        while not self.done.wait(.02):
            before=time.monotonic();wall=time.time();after=time.monotonic()
            if after-before>.01:continue
            offset=wall-(before+after)/2
            if previous is not None and abs(offset-previous)>.05:
                self.events.append({'elapsed_s':after-self.started,'wall_time':wall,'offset_step_s':offset-previous})
            previous=offset
    def start(self):self.thread.start()
    def stop(self):self.done.set();self.thread.join(timeout=1)


class Runner:
    listening = staticmethod(listening)

    def __init__(self,args):
        self.args=args;self.owned=[];self.handles=[];self.previous_scene=None

    @property
    def docker_exec(self):
        # Editor-only annotation shares the port checks but has no ROS install.
        return ['docker','exec',*docker_port_args(self.args),'-e',f'SIMULATION_INSTALL={self.args.install}']

    def docker(self,command,**kwargs):
        return subprocess.run([*self.docker_exec,self.args.container,*command],check=True,**kwargs)
    def ports_free(self):
        return not any(self.listening(port) for port in (self.args.master_port,self.args.tcp_port))
    def stop(self):
        if not self.owned:return
        while self.owned:
            process,pidfile=self.owned.pop()
            if process.poll() is None:
                code = '''import os, pathlib, signal, sys
p = pathlib.Path(sys.argv[1])
os.killpg(int(p.read_text()), signal.SIGINT)
p.unlink()
'''
                self.docker(['python3','-c',code,pidfile])
                process.wait(timeout=8)
            else:
                self.docker(['rm','-f',pidfile])
        for h in self.handles:h.close()
        self.handles.clear()
        end=time.monotonic()+10
        while not self.ports_free() and time.monotonic()<end:time.sleep(.1)
        if not self.ports_free():raise RuntimeError('Owned ROS stack did not release ports; stopped batch')
    def editor(self,action,scene=None,request=None):
        identity=str(uuid.uuid4());command=self.args.editor_output/'editor-command.json'
        if command.exists():raise RuntimeError('Another Editor command is pending')
        payload={'id':identity,'action':action}
        if scene:payload['scene']=scene
        if request:payload['output']=str(Path(request).resolve())
        tmp=command.with_suffix('.'+identity+'.tmp');tmp.write_text(json.dumps(payload));tmp.replace(command)
        end=time.monotonic()+120
        while time.monotonic()<end:
            log=self.args.editor_log.read_text(errors='replace')
            if 'DIFF_EXEC_COMMAND_DONE id='+identity+' action=' in log:return
            if not command.exists() and ('error CS' in log[-10000:]):raise RuntimeError('Unity compilation failed')
            time.sleep(.1)
        raise RuntimeError('Editor command timed out: '+action)
    def editor_status(self,playing,scene=None):
        expected={'office':'Office','neighborhood':'Neighborhood','timber_house':'TimberHouse'}.get(scene)
        end=time.monotonic()+45
        status=self.args.editor_output/'runtime-status.json'
        while time.monotonic()<end:
            if status.exists():
                d=json.loads(status.read_text())
                if d['playing']==playing and (not expected or expected in d['scenes']):return
            time.sleep(.1)
        raise RuntimeError('Unity did not enter the requested state')
    def launch(self,action,case,output):
        pid='/tmp/diff-exec-example-'+str(uuid.uuid4())+'.pid'
        env=['-e','SIM_PROFILE='+self.args.profile,'-e','SIM_SEED='+str(self.args.seed),'-e','SCENE='+case['scene'],'-e','CASE_JSON='+json.dumps(case,ensure_ascii=False),'-e','MODEL_URL='+self.args.model_url]
        if action == 'vln':
            env.extend(['-e', 'OUTPUT_MODE='+self.args.output_mode])
        shell='echo $$ > "$1"; shift; exec bash simulation/scripts/run.sh "$@"'
        command=[*self.docker_exec,*env,self.args.container,'/usr/local/bin/diff-exec-entrypoint','setsid','--wait','bash','-c',shell,'_',pid,action]
        h=(output/(action+'.log')).open('w');self.handles.append(h)
        p=subprocess.Popen(command,stdout=h,stderr=subprocess.STDOUT);self.owned.append((p,pid))
    def initialized(self,output):
        end=time.monotonic()+60;p=output/'vln.log'
        while time.monotonic()<end:
            if p.exists() and 'Initialization complete' in p.read_text(errors='replace'):return
            if self.owned[-1][0].poll() is not None:raise RuntimeError('VLN launch exited; inspect vln.log')
            time.sleep(.1)
        raise RuntimeError('VLN initialization timed out')
    def episode(self,case,gt,output):
        if not self.ports_free():raise RuntimeError(f'ROS {self.args.master_port}/Endpoint {self.args.tcp_port} already in use; stop the existing stack explicitly first')
        output.mkdir(parents=True,exist_ok=False)
        report={'case_id':case['id'],'success':False}
        clock=ClockMonitor();clock.start()
        try:
            name={'office':'Office','neighborhood':'Neighborhood','timber_house':'TimberHouse'}[case['scene']]
            scene_file=self.args.project/'Assets/Scenes'/(name+'.unity')
            if hashlib.sha256(scene_file.read_bytes()).hexdigest()!=gt['scene_sha256']:
                raise RuntimeError('Scene fingerprint differs from ground truth; regenerate/review annotations')
            self.editor('stop');self.editor_status(False)
            self.editor('open',scene=case['scene']);self.editor_status(True,case['scene'])
            self.editor('examples_fingerprint',request=output/'scene_fingerprint.json')
            fingerprint=json.loads((output/'scene_fingerprint.json').read_text())
            if gt.get('asset_dependency_hash') and fingerprint['assetDependencyHash']!=gt['asset_dependency_hash']:
                raise RuntimeError('Scene asset dependencies differ from ground truth')
            self.launch('sim',case,output)
            end=time.monotonic()+25
            while self.ports_free() and time.monotonic()<end:time.sleep(.1)
            # Endpoint must be listening before a health checker joins this master.
            while time.monotonic()<end:
                if self.listening(self.args.tcp_port):break
                time.sleep(.1)
            else:raise RuntimeError('Simulation failed to start')
            with (output/'preflight.log').open('w') as h:
                self.docker(['/usr/local/bin/diff-exec-entrypoint','rosrun','diff_exec_unity_bridge','sensor_health.py','--flight-ready','--timeout','30'],stdout=h,stderr=subprocess.STDOUT,timeout=40)
            self.launch('vln',case,output);self.initialized(output)
            remote='/logs/examples/'+str(uuid.uuid4())
            pid='/tmp/diff-exec-example-'+str(uuid.uuid4())+'.pid'
            command=[*self.docker_exec,'-i','-e','EXAMPLE_JSON='+json.dumps(case,ensure_ascii=False),self.args.container,
                     '/usr/local/bin/diff-exec-entrypoint','setsid','--wait','bash','-c',
                     'echo $$ > "$1"; shift; exec python3 - --output "$1"','_',pid,remote]
            h=(output/'collector.log').open('w');self.handles.append(h)
            collector=subprocess.Popen(command,stdin=subprocess.PIPE,text=True,stdout=h,stderr=subprocess.STDOUT)
            self.owned.append((collector,pid))
            collector.communicate(input=(ROOT/'simulation/examples/episode.py').read_text(),timeout=case.get('timeout_s',60)+65)
            # episode.py returns 1 for an incomplete task. Preserve its evidence for scoring.
            if collector.returncode not in (0, 1):
                raise RuntimeError(f'Collector exited with code {collector.returncode}; inspect collector.log')
            archive=self.docker(['tar','-C',remote,'-cf','-','.'],capture_output=True).stdout
            with tarfile.open(fileobj=io.BytesIO(archive)) as tf:
                for member in tf:
                    if not member.isfile():continue
                    name=PurePosixPath(member.name).name
                    if name not in ('episode.json','odometry.csv','start.jpg'):raise RuntimeError('Unexpected episode artifact')
                    (output/name).write_bytes(tf.extractfile(member).read())
            episode=json.loads((output/'episode.json').read_text())
            if collector.returncode != (0 if episode['request_completed'] else 1):
                raise RuntimeError('Collector exit status disagrees with episode.json')
            request={'output':str((output/'geometry_audit.json').resolve()),'trajectory':str((output/'odometry.csv').resolve()),
                     'target_path':gt.get('target',{}).get('path','') if case['category']=='navigation' else '',
                     'radius':gt['clearance_radius_m'],'grounded_points':[point(t['object']) for t in episode.get('targets',[]) if t['visible']]}
            (output/'audit_request.json').write_text(json.dumps(request,indent=2)+'\n');self.editor('examples_audit',request=output/'audit_request.json')
            rows=list(csv.DictReader((output/'odometry.csv').open()));audit=json.loads((output/'geometry_audit.json').read_text())
            domain=json.loads((self.args.corpus/gt['layout_domain']).read_text()) if gt.get('layout_domain') else None
            report=score(case,gt,episode,rows,audit,domain);report.update(case_id=case['id'],scene=case['scene'],category=case['category'])
        except Exception as error:
            report.update(error=str(error),failure_class='infrastructure_or_initialization')
        finally:
            self.stop();clock.stop();report['host_clock_steps']=clock.events
            (output/'evaluation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
        return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['list','validate','run']);p.add_argument('--corpus',type=Path,default=Path(__file__).resolve().parent)
    selection=p.add_mutually_exclusive_group();selection.add_argument('--case');selection.add_argument('--scene');selection.add_argument('--pilot',action='store_true');selection.add_argument('--all',action='store_true')
    p.add_argument('--output',type=Path);p.add_argument('--container',default='diff-exec-simulation-algorithm-1')
    p.add_argument('--editor-output',type=Path,default=ROOT/'.simulation/unity');p.add_argument('--editor-log',type=Path,default=ROOT/'.simulation/unity-editor.log')
    p.add_argument('--project',type=Path);p.add_argument('--model-url',default='http://127.0.0.1:2231/v1')
    p.add_argument('--output-mode','--output_mode',choices=['2d','3d'],default=os.environ.get('OUTPUT_MODE','2d'))
    p.add_argument('--profile',choices=['baseline','realistic','randomized'],default='baseline')
    p.add_argument('--seed',type=int,default=42)
    p.add_argument('--install',choices=['auto','prebuilt','local'],default='auto')
    add_port_arguments(p)
    args=p.parse_args();args.corpus=args.corpus.resolve();manifest=json.loads((args.corpus/'manifest.json').read_text())
    if args.output_mode not in ('2d','3d'):
        p.error('OUTPUT_MODE must be 2d or 3d')
    if args.action=='validate':print(json.dumps(validate_suite(args.corpus),indent=2));return 0
    cases=[]
    for path in manifest['cases']:
        case,gt=load_case(args.corpus/path)
        if args.case and case['id']!=args.case:continue
        if args.scene and case['scene']!=args.scene:continue
        if args.pilot and case['id'] not in manifest['pilot']:continue
        cases.append((case,gt))
    if not cases:raise SystemExit('No matching examples')
    if args.action=='list':
        for case,_ in cases:print(case['id'],case['category'],case['steps'][0]['instruction'])
        return 0
    if not any((args.case,args.scene,args.pilot,args.all)):raise SystemExit('Explicitly choose --case, --scene, --pilot or --all')
    if args.output is None or args.project is None:raise SystemExit('--output and --project are required')
    validate_suite(args.corpus)
    code_sha256={name:hashlib.sha256((ROOT/'simulation/examples'/name).read_bytes()).hexdigest()
                 for name in ('run.py','episode.py','corpus.py','tcp_ports.py')}
    args.output=args.output.resolve();args.output.mkdir(parents=True,exist_ok=False)
    runner=Runner(args);results=[]
    try:
        for case,gt in cases:
            print('RUN',case['id'],flush=True)
            result=runner.episode(case,gt,args.output/case['id']);results.append(result)
            print('RESULT',case['id'],result['success'],result.get('failed_checks',result.get('error')),flush=True)
            summary={'profile':args.profile,'seed':args.seed,'output_mode':args.output_mode,
                     'attempted':len(results),'passed':sum(x['success'] for x in results),'results':results,
                     'all_attempts_counted':True,'automatic_task_retries':False,'data_sha256':manifest.get('data_sha256'),
                     'execution_code_sha256':code_sha256}
            (args.output/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
    finally:runner.stop()
    return 0 if all(x['success'] for x in results) else 1


if __name__=='__main__':raise SystemExit(main())

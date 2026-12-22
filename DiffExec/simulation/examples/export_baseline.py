#!/usr/bin/env python3
"""Export every attempted case, including failures, separately from ground truth."""
import argparse
from collections import Counter,defaultdict
import gzip
import hashlib
import json
from pathlib import Path
import shutil
from corpus import validate_suite


def save(path,data):
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--provenance',type=Path,required=True)
    p.add_argument('--corpus',type=Path,default=Path(__file__).resolve().parent)
    a=p.parse_args();validate_suite(a.corpus)
    manifest=json.loads((a.corpus/'manifest.json').read_text());run=json.loads((a.run/'summary.json').read_text())
    provenance=json.loads(a.provenance.read_text())
    if run.get('data_sha256')!=manifest['data_sha256'] or provenance.get('data_sha256')!=manifest['data_sha256']:
        raise SystemExit('Dataset fingerprint mismatch')
    if not run.get('execution_code_sha256') or run['execution_code_sha256']!=provenance.get('execution_code_sha256'):
        raise SystemExit('Execution code provenance is absent or differs from the recorded run')
    known={json.loads((a.corpus/f).read_text())['id']:json.loads((a.corpus/f).read_text()) for f in manifest['cases']}
    ids=[r['case_id'] for r in run['results']]
    if len(ids)!=len(set(ids)) or len(ids)!=run['attempted'] or not set(ids)<=known.keys():
        raise SystemExit('Invalid attempted-case accounting')
    if run['passed']!=sum(bool(r['success']) for r in run['results']):
        raise SystemExit('Passed-case count differs from results')
    observed={d.name for d in a.run.iterdir() if d.is_dir() and (d/'evaluation.json').exists()}
    if observed!=set(ids):raise SystemExit('Summary omits attempted case directories')
    a.output.mkdir(parents=True,exist_ok=False)
    scenes=defaultdict(Counter);categories=defaultdict(Counter);failures=Counter();artifacts={}
    results=[]
    for result in run['results']:
        identity=result['case_id'];case=known[identity];source=a.run/identity;dest=a.output/identity;dest.mkdir()
        disk=json.loads((source/'evaluation.json').read_text())
        if result!=disk:raise ValueError('Summary differs from evaluation: '+identity)
        for filename in ('episode.json','evaluation.json','start.jpg','scene_fingerprint.json'):
            if (source/filename).exists():shutil.copyfile(source/filename,dest/filename)
        if (source/'geometry_audit.json').exists():
            audit=json.loads((source/'geometry_audit.json').read_text())
            # The raw log is retained locally. Published evidence uses portable paths.
            for key in ('trajectory','trajectoryPath','trajectory_path'):
                if key in audit:audit[key]='odometry.csv.gz'
            save(dest/'geometry_audit.json',audit)
        if (source/'odometry.csv').exists():
            with (dest/'odometry.csv.gz').open('wb') as f:
                with gzip.GzipFile(fileobj=f,mode='wb',mtime=0,filename='') as compressed:
                    compressed.write((source/'odometry.csv').read_bytes())
        for group,label in ((scenes,case['scene']),(categories,case['category'])):
            group[label]['attempted']+=1;group[label]['passed']+=int(result['success'])
        if not result['success']:
            for check in result.get('failed_checks',[]) or [result.get('failure_class','unknown')]:failures[check]+=1
        results.append({**result,'scene':case['scene'],'category':case['category']})
    save(a.output/'provenance.json',provenance)
    summary={**run,'results':results,'by_scene':dict(scenes),'by_category':dict(categories),
             'failed_check_counts':dict(failures),'coverage':'all_100' if len(ids)==100 else 'partial',
             'host_clock_step_cases':sum(bool(r.get('host_clock_steps')) for r in results),
             'interpretation':'One attempt per selected case, no success-rate stability claim. Failures and initialization failures are included.'}
    save(a.output/'summary.json',summary)
    for file in sorted(a.output.rglob('*')):
        if file.is_file():artifacts[str(file.relative_to(a.output))]=hashlib.sha256(file.read_bytes()).hexdigest()
    save(a.output/'SHA256SUMS.json',artifacts)
    print(json.dumps({k:summary[k] for k in ('attempted','passed','coverage','by_scene','by_category','host_clock_step_cases')},indent=2))


if __name__=='__main__':main()

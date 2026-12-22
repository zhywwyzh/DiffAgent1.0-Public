#!/usr/bin/env python3
"""Read-only Unity probes, reference screenshots and geometry certificates."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
from run import Runner
from tcp_ports import add_port_arguments
from corpus import QUOTAS,load_case,vector
from domain import allowed,path_allowed


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['probe','visibility','capture','certify']);p.add_argument('--scene',choices=list(QUOTAS))
    p.add_argument('--corpus',type=Path,default=Path(__file__).resolve().parent);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--editor-output',type=Path,required=True);p.add_argument('--editor-log',type=Path,required=True)
    p.add_argument('--probes',type=Path)
    p.add_argument('--container',default='diff-exec-simulation-algorithm-1')
    add_port_arguments(p)
    a=p.parse_args();a.output=a.output.resolve();a.output.mkdir(parents=True,exist_ok=True)
    a.corpus=a.corpus.resolve();r=Runner(a)
    if not r.ports_free():raise SystemExit('Stop active algorithm/simulation before offline annotation')
    manifest=json.loads((a.corpus/'manifest.json').read_text()) if a.action not in ('probe','visibility') else None
    if manifest and manifest.get('artifact_sha256'):
        raise SystemExit('Refusing to modify a frozen corpus; generate and review a new version')
    for scene in ([a.scene] if a.scene else QUOTAS):
        print(a.action,scene,flush=True)
        r.editor('stop');r.editor_status(False);r.editor('open',scene=scene);r.editor_status(True,scene)
        fingerprint_file=a.output/(scene+'-fingerprint.json');r.editor('examples_fingerprint',request=fingerprint_file)
        fingerprint=json.loads(fingerprint_file.read_text())
        if a.action=='visibility':
            import shutil
            folder=(a.probes or a.output).resolve();path=folder/(scene+'-probe.json');backup=folder/(scene+'-geometric-probe.json')
            if not backup.exists():shutil.copyfile(path,backup)
            probe=json.loads(backup.read_text());nodes=probe['nodes'];views=[]
            if probe['sceneSha256']!=fingerprint['sceneSha256']:
                raise RuntimeError('Scene changed after geometric probing')
            for target in probe['targets']:
                remaining=sorted(target['starts']);selected=[]
                while remaining and len(selected)<80:
                    node=max(remaining,key=lambda i:min((math.dist(vector(nodes[i]['position']),vector(nodes[j]['position'])) for j in selected),default=100.))
                    remaining.remove(node);selected.append(node)
                    pos=vector(nodes[node]['position']);center=vector(target['geometry']['center'])
                    views.append({'node':node,'target_path':target['semantic']['path'],
                                  'start':{'position':nodes[node]['position'],'yaw_deg':math.degrees(math.atan2(center[1]-pos[1],center[0]-pos[0]))}})
            raw=a.output/(scene+'-visibility.json');request=a.output/(scene+'-visibility-request.json')
            request.write_text(json.dumps({'output':str(raw),'views':views},indent=2)+'\n')
            r.editor('examples_visibility',request=request)
            rows=json.loads(raw.read_text())['rows'];lookup={(v['target_path'],v['node']):v for v in rows}
            for target in probe['targets']:
                valid={i:lookup[(target['semantic']['path'],i)] for i in target['starts'] if (target['semantic']['path'],i) in lookup
                       and lookup[(target['semantic']['path'],i)]['visible_pixels']>=40 and lookup[(target['semantic']['path'],i)]['fraction']>=.5}
                target['starts']=sorted(valid);target['visibility']={str(k):v for k,v in valid.items()}
                print('VISIBLE',scene,target['semantic']['label'],len(valid),flush=True)
            probe['visibility_criteria']={'min_pixels':40,'min_fraction':.5,'resolution':[320,240],'transparent_occluders':'conservatively opaque'}
            path.write_text(json.dumps(probe,ensure_ascii=False,indent=2)+'\n');continue
        if a.action=='probe':
            config=json.loads((a.corpus/'scenes'/(scene+'.json')).read_text());b=config['sampling_bounds']
            request={'output':str(a.output/(scene+'-probe.json')),'targets':config['targets'],
                     'minX':b[0],'maxX':b[1],'minY':b[2],'maxY':b[3],'floorZ':b[4],
                     'maxFloorZ':config.get('max_floor_z',b[4]),'flightZ':b[5],'step':config['step_m']}
            path=a.output/(scene+'-request.json');path.write_text(json.dumps(request,ensure_ascii=False,indent=2)+'\n')
            r.editor('examples_export',request=a.output/(scene+'-catalog.json'))
            r.editor('examples_probe',request=path);continue
        captures=[]
        for relative in manifest['cases']:
            case_path=a.corpus/relative;case,gt=load_case(case_path)
            if case['scene']!=scene:continue
            if a.action=='capture':
                captures.append({'output':str(case_path.parent/'start.jpg'),'start':case['start']});continue
            trajectory=case_path.parent/gt.get('reference_path','start_pose.csv')
            if 'reference_path' not in gt:
                with trajectory.open('w') as f:
                    w=csv.writer(f);w.writerow(['index','x','y','z']);w.writerow([0,*vector(case['start']['position'])])
            raw=a.output/(case['id']+'-geometry.json')
            request={'output':str(raw),'trajectory':str(trajectory),'radius':gt['clearance_radius_m'],
                     'target_path':gt.get('target',{}).get('path','') if case['category']=='navigation' else ''}
            path=a.output/(case['id']+'-request.json');path.write_text(json.dumps(request,indent=2)+'\n');r.editor('examples_audit',request=path)
            cert=json.loads(raw.read_text());cert['trajectory']=trajectory.name
            cert['scene_sha256']=gt['scene_sha256'];cert['radius_m']=gt['clearance_radius_m']
            gt['asset_dependency_hash']=fingerprint['assetDependencyHash']
            cert['asset_dependency_hash']=fingerprint['assetDependencyHash']
            if not cert['collision_free']:raise RuntimeError('Reference/start intersects geometry: '+case['id'])
            if case['category']=='navigation' and not .65 <= cert['target_distance_3d'] <= 1.35:
                raise RuntimeError('Reference goal outside true target region: '+case['id'])
            (case_path.parent/'geometry_certificate.json').write_text(json.dumps(cert,ensure_ascii=False,indent=2)+'\n')
            gt['geometry_certificate']='geometry_certificate.json'
            gt['reference_input_sha256']=hashlib.sha256(trajectory.read_bytes()).hexdigest()
            domain_file=a.corpus/'domains'/(scene+'.json');domain=json.loads(domain_file.read_text())
            points=[[float(row[k]) for k in 'xyz'] for row in csv.DictReader(trajectory.open())]
            if not path_allowed(points,domain):raise RuntimeError('Reference leaves reviewed layout: '+case['id'])
            layout={'schema_version':1,'case_id':case['id'],'scene':scene,'kind':domain['kind'],
                    'start_inside':allowed(points[0],domain),'goal_inside':allowed(points[-1],domain),'entire_reference_inside':True,
                    'boundary_margin_m':domain['boundary_margin_m'],'domain_sha256':hashlib.sha256(domain_file.read_bytes()).hexdigest(),
                    'reference_input_sha256':gt['reference_input_sha256'],
                    'method':'Point-in-polygon and continuous segment-to-boundary clearance; scene Collider clearance certified separately.'}
            (case_path.parent/'layout_certificate.json').write_text(json.dumps(layout,ensure_ascii=False,indent=2)+'\n')
            gt['layout_domain']='domains/'+scene+'.json';gt['layout_certificate']='layout_certificate.json'
            if case['category']=='navigation':
                target=gt['target']['center'];yaw=math.degrees(math.atan2(target['y']-points[-1][1],target['x']-points[-1][0]))
                gt['goal_pose']={'position':dict(zip('xyz',points[-1])),'yaw_deg':yaw}
                gt['goal_pose_role']='One geometry-clear reference solution; valid navigation endpoints are defined by the target standoff region, not this unique pose.'
            else:gt['goal_pose']=gt.get('expected_pose',case['start'])
            (case_path.parent/'ground_truth.json').write_text(json.dumps(gt,ensure_ascii=False,indent=2)+'\n')
            print('CERTIFIED',case['id'],cert['samples'],flush=True)
        if captures:
            path=a.output/(scene+'-captures.json');path.write_text(json.dumps({'captures':captures},indent=2)+'\n');r.editor('examples_capture_batch',request=path)
    return 0


if __name__=='__main__':raise SystemExit(main())

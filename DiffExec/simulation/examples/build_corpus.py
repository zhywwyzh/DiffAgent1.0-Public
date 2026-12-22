#!/usr/bin/env python3
"""Build the fixed 100-case corpus from actual Unity geometry probes.

Generation never calls a language model. Reference polylines are geometry-clear
routes, not optimal paths and not recorded algorithm trajectories.
"""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
from corpus import QUOTAS, point, vector, reference_routes, path_to_goal
from domain import restrict_probe


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2)+'\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--probes', type=Path, required=True)
    parser.add_argument('--output', type=Path, default=Path(__file__).resolve().parent)
    args = parser.parse_args()
    out = args.output.resolve()
    if (out/'manifest.json').exists():
        raise SystemExit('Refusing to overwrite an existing corpus manifest')
    manifest = {'schema_version':1, 'coordinate_frame':'ROS world, meters, yaw degrees CCW',
                'cases':[], 'pilot':[], 'reference_paths':'Geometry-clear, untimed polylines; not optimal trajectories.'}
    capture_requests = {}
    for scene, quota in QUOTAS.items():
        source = args.probes/(scene+'-probe.json')
        probe = json.loads(source.read_text())
        domain=json.loads((Path(__file__).resolve().parent/'domains'/(scene+'.json')).read_text())
        save(out/'domains'/(scene+'.json'),domain)
        probe=restrict_probe(probe,domain)
        config = json.loads((Path(__file__).resolve().parent/'scenes'/(scene+'.json')).read_text())
        nodes, used, index = probe['nodes'], [], 0
        targets = []
        for t in probe['targets']:
            distances, following = reference_routes(probe, t['goals'])
            available = [i for i in t['starts'] if i in distances and 1.0 <= distances[i] <= 12.]
            if available:
                targets.append((t, available, distances, following))
        if len(targets) < 3:
            raise ValueError(scene+': need at least three reachable visible target objects')
        print(scene, 'eligible targets', [(x[0]['semantic']['label'],len(x[1])) for x in targets], flush=True)
        capture_requests[scene] = []
        def choose(candidates):
            def distance_from_used(i):
                return min((math.dist(vector(nodes[i]['position']), vector(nodes[j]['position'])) for j in used),default=100.)
            candidates = [i for i in candidates if distance_from_used(i) >= .55]
            if not candidates: raise ValueError(scene+': insufficient distinct clear starts')
            chosen = max(sorted(candidates), key=lambda i:(min(5., distance_from_used(i)), -i))
            used.append(chosen)
            return chosen
        def emit(category, start_index, yaw, instruction, truth, route, channel='task'):
            nonlocal index
            index += 1;identity=f'{scene}_{index:03d}';directory=out/'cases'/identity
            case={'schema_version':1,'id':identity,'scene':scene,'category':category,
                  'start':{'position':point(vector(nodes[start_index]['position'])),'yaw_deg':round(yaw,5)},
                  'steps':[{'channel':channel,'instruction':instruction}], 'timeout_s':60,
                  'description':'A fixed starting pose and one independently scored capability.'}
            ground={'schema_version':1,'source':'unity_scene_geometry_and_reviewed_semantics',
                    'scene_sha256':probe['sceneSha256'],'clearance_radius_m':.22,
                    'reference_clearance_radius_m':probe['clearanceRadius'],
                    'generation_checks':{'start_clear':True,'reference_edges_clear':True},**truth}
            if route:
                ground['reference_path']='reference_path.csv'
                directory.mkdir(parents=True,exist_ok=True)
                with (directory/'reference_path.csv').open('w') as f:
                    writer=csv.writer(f);writer.writerow(['index','x','y','z'])
                    for k,i in enumerate(route):writer.writerow([k,*[round(v,6) for v in vector(nodes[i]['position'])]])
            save(directory/'case.json',case);save(directory/'ground_truth.json',ground)
            manifest['cases'].append(str((directory/'case.json').relative_to(out)))
            if category=='navigation' and index<=2 or category!='navigation' and (index-quota-1)%3==0:
                manifest['pilot'].append(identity)
            capture_requests[scene].append({'output':str(directory/'start.jpg'),'start':case['start']})
        qa = config.get('qa', [])
        if len(qa)!=3:raise ValueError(scene+': provide three reviewed QA specifications')
        qa_plan=[]
        for q in qa:
            matches=[t for t in targets if t[0]['semantic']['path']==q['target_path']]
            if not matches:raise ValueError('QA target has no rendered-visible start: '+q['target_path'])
            t,c,_,_=matches[0];qa_plan.append((q,t,choose(c)))
        nav_targets=[t for t in targets if len(t[1])>=3]
        if not nav_targets:raise ValueError('No sufficiently varied navigation starts')
        for n in range(quota):
            for offset in range(len(nav_targets)):
                t,candidates,distances,following=nav_targets[(n+offset)%len(nav_targets)]
                try:i=choose(candidates);break
                except ValueError:continue
            else:raise ValueError(scene+': rendered-visible starts exhausted')
            start=vector(nodes[i]['position']);center=vector(t['geometry']['center'])
            yaw=math.degrees(math.atan2(center[1]-start[1],center[0]-start[0]))
            route=path_to_goal(i,following)
            emit('navigation',i,yaw,'移动到正前方的'+t['semantic']['label']+'前1米处',
                 {'target':{**t['geometry'],'label':t['semantic']['label']},
                  'standoff_m':1.,'standoff_tolerance_m':.35,'grounding_tolerance_m':.35,
                  'distance_metric':'closest_target_collider_3d',
                  'height_range_m':[config['sampling_bounds'][4]+.22,2.],
                  'visibility_certificate':t.get('visibility',{}).get(str(i)),
                  'generation_checks':{'start_clear':True,'target_visible_at_start':True,'reference_edges_clear':True}},route)
        pool=sorted(set(i for _,c,_,_ in targets for i in c))
        for q,t,i in qa_plan:
            p=vector(nodes[i]['position']);target=vector(t['geometry']['center'])
            yaw=math.degrees(math.atan2(target[1]-p[1],target[0]-p[0]))
            emit('qa',i,yaw,q['question'],{'accepted_answers':q['accepted_answers'],
                 'answer_rule':'Normalized short reference answer, reviewed against start.jpg',
                 'target':t['geometry'],'visibility_certificate':t.get('visibility',{}).get(str(i))},None,'chat')
        for n,delta in enumerate((90.,-90.,180.)):
            i=choose(pool);yaw=(n*75.)-90.
            emit('rotate',i,yaw,('向左' if delta>0 else '向右')+'原地旋转'+str(int(abs(delta)))+'度',
                 {'expected_pose':{'position':point(vector(nodes[i]['position'])),'yaw_deg':yaw+delta},
                  'position_tolerance_m':.2,'yaw_tolerance_deg':5.},None)
        for n,direction in enumerate(('前','左','后')):
            k=(0,2,4)[n];w=probe['width'];di=(1,w,-1)[n]
            available=[i for i in pool if nodes[i]['edges']&(1<<k) and 0<=i+di<len(nodes)
                       and nodes[i+di]['edges']&(1<<k)]
            i=choose(available);target=i+2*di
            offset={'前':0.,'左':90.,'后':180.}[direction];yaw=k*45.-offset
            emit('translate',i,yaw,'向'+direction+'移动'+str(round(probe['step']*2,2))+'米',
                 {'expected_pose':{'position':point(vector(nodes[target]['position'])),'yaw_deg':yaw},
                  'position_tolerance_m':.3,'yaw_tolerance_deg':5.},[i,i+di,target])
        save(out/'provenance'/(scene+'.json'),{'scene_sha256':probe['sceneSha256'],
             'probe_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),
             'exporter_sha256':hashlib.sha256((Path(__file__).resolve().parents[1]/'unity/Assets/DiffExecSimulation/Editor/DiffExecExamples.cs').read_bytes()).hexdigest(),
             'eligible_targets':[t[0]['geometry'] for t in targets],
             'reference_clearance_radius_m':probe['clearanceRadius'],'grid_step_m':probe['step'],
             'semantic_review':'Review start images before release; do not infer answers from baseline outputs.'})
        save(args.probes/(scene+'-captures.json'),{'captures':capture_requests[scene]})
    save(out/'manifest.json',manifest)
    print('Generated',len(manifest['cases']),'cases,',len(manifest['pilot']),'pilot cases')


if __name__=='__main__':main()

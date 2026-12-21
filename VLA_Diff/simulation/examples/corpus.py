"""Portable example schema, geometry-only reference paths and independent scoring."""
import csv
import heapq
import hashlib
import json
import math
from pathlib import Path
import re

QUOTAS = {'office': 25, 'neighborhood': 24, 'timber_house': 24}
CATEGORIES = ('navigation', 'qa', 'rotate', 'translate')
DX = (1, 1, 0, -1, -1, -1, 0, 1)
DY = (0, 1, 1, 1, 0, -1, -1, -1)


def vector(v):
    return [float(v[k]) for k in ('x', 'y', 'z')]


def point(v):
    return dict(zip(('x', 'y', 'z'), [round(x, 6) for x in v]))


def angle_error(a, b):
    return abs((a-b+180) % 360-180)


def normalize_answer(answer):
    answer=re.sub(r'[\s，。！？、:：;；"“”\'`*]+','',answer).lower()
    # Optional 色 is a grammatical suffix, not a different color or fuzzy match.
    color=re.fullmatch(r'((?:深|浅)?(?:黑|白|灰|红|橙|黄|绿|青|蓝|紫|棕|褐|粉|银|金)|米白|银灰|藏青|藏蓝)(?:色)?',answer)
    return color.group(1) if color else answer


def yaw_from_row(row):
    x, y, z, w = [float(row[k]) for k in ('qx', 'qy', 'qz', 'qw')]
    return math.degrees(math.atan2(2*(w*z+x*y), 1-2*(y*y+z*z)))


def load_case(path):
    path = Path(path)
    case = json.loads(path.read_text())
    gt = json.loads((path.parent/'ground_truth.json').read_text())
    validate_case(case, gt)
    return case, gt


def validate_case(case, gt):
    if case.get('schema_version') != 1 or gt.get('schema_version') != 1:
        raise ValueError('Unsupported example schema')
    if case.get('scene') not in QUOTAS or case.get('category') not in CATEGORIES:
        raise ValueError('Unknown scene/category')
    if not re.fullmatch(r'(office|neighborhood|timber_house)_\d{3}', case.get('id', '')):
        raise ValueError('Invalid case ID')
    p = vector(case['start']['position'])+[float(case['start']['yaw_deg'])]
    if not all(math.isfinite(x) for x in p):
        raise ValueError('Nonfinite starting pose')
    if not 1 <= len(case['steps']) <= 2 or any(not s.get('instruction', '').strip() for s in case['steps']):
        raise ValueError('Each case needs one or two explicit instructions')
    if any(s.get('channel') not in ('task', 'chat') for s in case['steps']):
        raise ValueError('Invalid request channel')
    if gt.get('source') != 'unity_scene_geometry_and_reviewed_semantics':
        raise ValueError('Ground truth must be independent of model outputs')
    if not re.fullmatch(r'[0-9a-f]{64}', gt.get('scene_sha256', '')):
        raise ValueError('Missing scene fingerprint')
    if gt.get('asset_dependency_hash') and not re.fullmatch(r'[0-9a-f]{32}',gt['asset_dependency_hash']):
        raise ValueError('Invalid Unity asset dependency fingerprint')
    if case['category'] in ('navigation','qa'):
        v=gt.get('visibility_certificate')
        if not v or v['visible_pixels']<40 or v['fraction']<.5:
            raise ValueError('Target must be visibly rendered at the start')
    if case['category'] == 'navigation':
        if not gt.get('target', {}).get('path') or not gt.get('reference_path'):
            raise ValueError('Navigation requires real target identity and reference path')
        if gt.get('distance_metric') != 'closest_target_collider_3d':
            raise ValueError('Navigation distance must use scene geometry')
    if case['category'] == 'qa' and not gt.get('accepted_answers'):
        raise ValueError('QA requires reviewed reference answers')
    if case['category'] in ('rotate', 'translate') and 'expected_pose' not in gt:
        raise ValueError('Motion requires an independently specified final pose')


def validate_suite(root):
    root = Path(root)
    manifest = json.loads((root/'manifest.json').read_text())
    for relative,expected in manifest.get('artifact_sha256',{}).items():
        import hashlib
        file=(root/relative).resolve()
        if root.resolve() not in file.parents or hashlib.sha256(file.read_bytes()).hexdigest()!=expected:
            raise ValueError('Frozen corpus artifact changed: '+relative)
    ids, positions, counts = set(), set(), {}
    for relative in manifest['cases']:
        p = (root/relative).resolve()
        if root.resolve() not in p.parents:
            raise ValueError('Case path escapes corpus')
        case, gt = load_case(p)
        if case['id'] in ids:
            raise ValueError('Duplicate ID')
        ids.add(case['id'])
        pos = (case['scene'], *vector(case['start']['position']))
        if pos in positions:
            raise ValueError('Starting XYZ reused within a scene')
        positions.add(pos)
        key = (case['scene'], case['category'])
        counts[key] = counts.get(key, 0)+1
        for required in ['start.jpg', gt.get('reference_path', 'ground_truth.json')]:
            if not (p.parent/required).is_file():
                raise ValueError('Missing artifact: '+str(p.parent/required))
        if gt.get('geometry_certificate'):
            certificate=json.loads((p.parent/gt['geometry_certificate']).read_text())
            if not certificate['collision_free'] or certificate['scene_sha256']!=gt['scene_sha256']:
                raise ValueError('Invalid geometry certificate')
            source=p.parent/gt.get('reference_path','start_pose.csv')
            import hashlib
            if hashlib.sha256(source.read_bytes()).hexdigest()!=gt['reference_input_sha256']:
                raise ValueError('Reference changed after geometric certification')
        if gt.get('layout_certificate'):
            from domain import path_allowed
            domain_path=root/gt['layout_domain'];domain=json.loads(domain_path.read_text())
            certificate=json.loads((p.parent/gt['layout_certificate']).read_text())
            if not all(certificate.get(k) for k in ('start_inside','goal_inside','entire_reference_inside')) or hashlib.sha256(domain_path.read_bytes()).hexdigest()!=certificate['domain_sha256']:
                raise ValueError('Invalid layout certificate')
            if certificate['case_id']!=case['id'] or certificate['scene']!=case['scene'] or certificate['reference_input_sha256']!=gt['reference_input_sha256']:
                raise ValueError('Layout certificate does not match this reference')
            rows=list(csv.DictReader((p.parent/gt.get('reference_path','start_pose.csv')).open()))
            if not path_allowed([[float(r[k]) for k in 'xyz'] for r in rows],domain):
                raise ValueError('Reference leaves the reviewed layout: '+case['id'])
        if gt.get('reference_path'):
            rows = list(csv.DictReader((p.parent/gt['reference_path']).open()))
            if not rows or math.dist(vector(case['start']['position']), [float(rows[0][k]) for k in ('x','y','z')]) > .001:
                raise ValueError('Reference path does not start at the specified pose')
    for scene, nav in QUOTAS.items():
        for category in CATEGORIES:
            if counts.get((scene, category), 0) != (nav if category == 'navigation' else 3):
                raise ValueError('Incorrect corpus quota: '+str((scene, category)))
    if len(ids) != 100 or not set(manifest['pilot']).issubset(ids) or len(manifest['pilot']) != 15:
        raise ValueError('Expected 100 cases and a 15-case pilot')
    return {'cases': len(ids), 'unique_start_positions': len(positions),
            'counts': {s: {c: counts[(s,c)] for c in CATEGORIES} for s in QUOTAS}}


def reference_routes(probe, goals):
    """Multi-source shortest paths on Unity-certified capsule-clear grid edges."""
    nodes, width = probe['nodes'], probe['width']
    distance, following = {}, {}
    queue = []
    for i in goals:
        distance[i] = 0.; following[i] = None; heapq.heappush(queue, (0., i))
    while queue:
        cost, current = heapq.heappop(queue)
        if cost != distance[current]: continue
        for k in range(8):
            if not nodes[current]['edges'] & (1 << k): continue
            other = current+DY[k]*width+DX[k]
            new = cost+probe['step']*(math.sqrt(2) if DX[k] and DY[k] else 1)
            if new < distance.get(other, math.inf):
                distance[other] = new; following[other] = current
                heapq.heappush(queue, (new, other))
    return distance, following


def path_to_goal(start, following):
    result, seen = [], set()
    while start is not None:
        if start in seen: raise ValueError('Reference path cycle')
        seen.add(start); result.append(start); start = following[start]
    return result


def score(case, gt, episode, rows, audit, layout_domain=None):
    """Use actual pose, reviewed answers and Unity collision/target checks."""
    if not episode.get('task_submitted', bool(episode.get('request_completed') or episode.get('steps'))):
        return {'success':False,'failure_class':'initialization','checks':{},'failed_checks':['episode_not_started'],'episode_error':episode.get('error')}
    checks, reasons = {}, []
    checks['transport_completed'] = bool(episode.get('request_completed'))
    checks['collision_free'] = bool(audit and audit.get('collision_free'))
    checks['has_observed_trajectory'] = bool(rows)
    if layout_domain is not None:
        from domain import path_allowed
        checks['within_reviewed_layout']=path_allowed([[float(r[k]) for k in 'xyz'] for r in rows],layout_domain)
    if rows:
        first, last = rows[0], rows[-1]
        end = [float(last[k]) for k in ('x','y','z')]
        checks['correct_start_position'] = math.dist([float(first[k]) for k in ('x','y','z')], vector(case['start']['position'])) <= .15
        checks['correct_start_heading'] = angle_error(yaw_from_row(first), case['start']['yaw_deg']) <= 3.
        cutoff = float(last['stamp'])-.8
        recent = [r for r in rows if float(r['stamp']) >= cutoff]
        elapsed = float(last['stamp'])-float(recent[0]['stamp'])
        positions=[[float(r[k]) for k in ('x','y','z')] for r in recent]
        travelled=sum(math.dist(a,b) for a,b in zip(positions,positions[1:]))
        speed = travelled/elapsed if elapsed > .1 else math.inf
        checks['settled'] = speed <= .15
        category = case['category']
        if category == 'navigation':
            d = float(audit.get('target_distance_3d', -1))
            checks['true_target_standoff'] = gt['standoff_m']-gt['standoff_tolerance_m'] <= d <= gt['standoff_m']+gt['standoff_tolerance_m']
            checks['grounded_correct_object'] = 0 <= audit.get('grounding_min_distance', -1) <= gt['grounding_tolerance_m']
            checks['permitted_height'] = gt['height_range_m'][0] <= end[2] <= gt['height_range_m'][1]
        elif category in ('rotate','translate'):
            target = gt['expected_pose']
            checks['correct_final_position'] = math.dist(end, vector(target['position'])) <= gt['position_tolerance_m']
            checks['correct_final_heading'] = angle_error(yaw_from_row(last), target['yaw_deg']) <= gt['yaw_tolerance_deg']
        elif category == 'qa':
            answer = normalize_answer(episode.get('answer',''))
            accepted = [normalize_answer(a) for a in gt['accepted_answers']]
            checks['correct_answer'] = answer in accepted
            checks['remained_at_start'] = math.dist(end, vector(case['start']['position'])) <= .2
    for name, value in checks.items():
        if not value: reasons.append(name)
    return {'success': bool(checks) and not reasons, 'checks': checks, 'failed_checks': reasons,
            'episode_error': episode.get('error'), 'answer': episode.get('answer'),
            'note': 'Transport success alone is insufficient; model estimates are not ground truth.'}

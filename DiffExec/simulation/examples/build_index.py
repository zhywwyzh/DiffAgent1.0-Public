#!/usr/bin/env python3
"""Rebuild the offline index from case files without changing frozen task data."""
import argparse
import csv
import html
import json
from pathlib import Path


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--corpus',type=Path,default=Path(__file__).resolve().parent)
    root=p.parse_args().corpus
    manifest=json.loads((root/'manifest.json').read_text());cards=[]
    records=[]
    with (root/'index.csv').open('w',newline='') as f:
        writer=csv.writer(f)
        writer.writerow(['id','scene','category','x','y','z','yaw_deg','channel','instruction','case_file'])
        for file in manifest['cases']:
            case=json.loads((root/file).read_text());folder=Path(file).parent.as_posix();start=case['start']
            gt=json.loads((root/folder/'ground_truth.json').read_text())
            records.append({'case_id':case['id'],'scene':case['scene'],'category':case['category'],
                            'start':start,'instructions':case['steps'],'ground_truth':gt})
            instructions=[]
            for step in case['steps']:
                writer.writerow([case['id'],case['scene'],case['category'],*[start['position'][k] for k in 'xyz'],
                                 start['yaw_deg'],step['channel'],step['instruction'],file])
                instructions.append(('/chat ' if step['channel']=='chat' else '')+step['instruction'])
            cards.append('<article data-scene="'+html.escape(case['scene'],quote=True)+'"><a href="'+html.escape(file,quote=True)+'">'
                         '<img loading="lazy" alt="'+html.escape(case['id'],quote=True)+'" src="'+folder+'/start.jpg"></a>'
                         '<b>'+html.escape(case['id'])+'</b><small> · '+html.escape(case['category'])+'</small>'
                         '<p>'+html.escape(' → '.join(instructions))+'</p><a href="'+folder+'/ground_truth.json">查看参考标注</a></article>')
    header='''<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Diff-Exec · 固定样例与参考标注</title><style>body{font:16px system-ui;margin:24px;background:#f5f5f2;color:#172524}main{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:20px}article{background:white;padding:16px;border-radius:12px}img{width:100%;height:auto}p{min-height:3em}select{font:inherit;padding:8px;margin-bottom:20px}</style>
<h1>Diff-Exec · 100 条固定样例</h1><p>数据版本　'''+html.escape(manifest.get('data_version','待冻结'))+'''</p><p>73 物体导航 · 9 视觉问答 · 9 原地旋转 · 9 定距平移。截图为实际 Unity 渲染；参考路径是几何可行折线。</p>
<select aria-label="场景" onchange="document.querySelectorAll('article').forEach(a=>a.hidden=this.value!='all'&amp;&amp;a.dataset.scene!=this.value)"><option value="all">全部场景</option><option>office</option><option>neighborhood</option><option>timber_house</option></select><main>
'''
    (root/'index.html').write_text(header+'\n'.join(cards)+'\n</main></html>\n')
    (root/'ground_truth.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in records))
    with (root/'ground_truth.csv').open('w',newline='') as f:
        writer=csv.writer(f);writer.writerow(['case_id','scene','category','instruction','start_x','start_y','start_z','start_yaw_deg',
            'goal_x','goal_y','goal_z','goal_yaw_deg','target_label','accepted_answers','reference_file','layout_domain'])
        for r in records:
            gt=r['ground_truth'];goal=gt.get('goal_pose',gt.get('expected_pose',r['start']))
            writer.writerow([r['case_id'],r['scene'],r['category'],' → '.join(s['instruction'] for s in r['instructions']),
                *[r['start']['position'][k] for k in 'xyz'],r['start']['yaw_deg'],*[goal['position'][k] for k in 'xyz'],goal['yaw_deg'],
                gt.get('target',{}).get('label',''),'|'.join(gt.get('accepted_answers',[])),gt.get('reference_path','start_pose.csv'),gt.get('layout_domain','')])
    print('Indexed',len(cards),'cases; frozen artifacts unchanged')


if __name__=='__main__':main()

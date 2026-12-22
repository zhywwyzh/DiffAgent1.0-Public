#!/usr/bin/env python3
"""Freeze reviewed case artifacts with content hashes; never includes baseline runs."""
import argparse
import hashlib
import json
from pathlib import Path
from corpus import validate_suite


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--corpus',type=Path,default=Path(__file__).resolve().parent)
    p.add_argument('--reviewed',action='store_true',help='Confirm that the maintainer reviewed actual start images and semantic answers')
    p.add_argument('--version',default='diff-exec-examples-v3')
    a=p.parse_args();root=a.corpus.resolve();manifest=json.loads((root/'manifest.json').read_text())
    if manifest.get('artifact_sha256'):raise SystemExit('Corpus already frozen; create a new version instead of silently changing it')
    if not a.reviewed:raise SystemExit('Review actual images and annotations before freezing')
    result=validate_suite(root);artifacts={}
    for case_file in manifest['cases']:
        folder=(root/case_file).parent;gt=json.loads((folder/'ground_truth.json').read_text())
        if not gt.get('geometry_certificate') or not gt.get('asset_dependency_hash'):
            raise ValueError('Every case needs geometry certification and an asset fingerprint')
        for name in ['case.json','ground_truth.json','start.jpg','geometry_certificate.json','layout_certificate.json',gt.get('reference_path','start_pose.csv')]:
            file=folder/name;artifacts[str(file.relative_to(root))]=hashlib.sha256(file.read_bytes()).hexdigest()
    for file in sorted(list((root/'domains').glob('*.json'))+list((root/'provenance').glob('*.json'))):
        artifacts[str(file.relative_to(root))]=hashlib.sha256(file.read_bytes()).hexdigest()
    for name in ('ground_truth.csv','ground_truth.jsonl'):
        artifacts[name]=hashlib.sha256((root/name).read_bytes()).hexdigest()
    manifest['data_version']=a.version
    manifest['camera']={'width':640,'height':480,'vertical_fov_deg':57,'body_forward':'ROS +X'}
    manifest['artifact_sha256']=dict(sorted(artifacts.items()))
    manifest['data_sha256']=hashlib.sha256(json.dumps(manifest['artifact_sha256'],sort_keys=True).encode()).hexdigest()
    manifest['semantic_review']='Scene asset labels and actual Unity image review, independent of Qwen baseline answers'
    (root/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({**result,'data_sha256':manifest['data_sha256']},indent=2))


if __name__=='__main__':main()

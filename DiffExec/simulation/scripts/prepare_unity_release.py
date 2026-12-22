#!/usr/bin/env python3
"""Create an independent 12-scene project, pin Git packages and preserve GUIDs."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil

ROOT=Path(__file__).resolve().parents[2]


def embed_packages(source,dest,record):
    manifest_path=dest/'Packages/manifest.json';manifest=json.loads(manifest_path.read_text())
    lock_path=dest/'Packages/packages-lock.json';lock=json.loads(lock_path.read_text());embedded={}
    for name,revision in record['git_packages'].items():
        cache=source/'Library/PackageCache'/(name+'@'+revision[:10])
        if not (cache/'package.json').is_file() or json.loads((cache/'package.json').read_text())['name']!=name:
            raise ValueError('Resolve the pinned source package before embedding: '+str(cache))
        package=dest/'Packages'/name
        shutil.copytree(cache,package,ignore=shutil.ignore_patterns('.git'),dirs_exist_ok=False)
        if name=='com.unity.robotics.ros-tcp-connector':
            shutil.copyfile(ROOT/'simulation/third_party/ROS-TCP-Connector.LICENSE',package/'LICENSE')
        hashes={str(p.relative_to(package)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(package.rglob('*')) if p.is_file()}
        embedded[name]={'git_revision':revision,'upstream':manifest['dependencies'][name],'artifact_sha256':hashes}
        manifest['dependencies'][name]='file:'+name
        spec=lock['dependencies'][name];spec.update(source='embedded',version='file:'+name);spec.pop('hash',None)
    record['embedded_git_packages']=embedded
    manifest_path.write_text(json.dumps(manifest,indent=2)+'\n');lock_path.write_text(json.dumps(lock,indent=2)+'\n')


def prepare(source,dest,embed=False):
    if dest.exists():raise ValueError('Destination exists; choose a new release directory')
    if source==dest or source in dest.parents:raise ValueError('Release destination must be outside source project')
    from launch import SCENES
    for scene in ('MainScene', *SCENES.values()):
        if not (source/'Assets/Scenes'/(scene+'.unity')).is_file():raise ValueError('Missing scene: '+scene)
    folders=('Assets','Packages','ProjectSettings','Inventory','Museum','Park','THIRD_PARTY')
    for folder in folders:
        if not (source/folder).is_dir():raise ValueError('Missing Unity folder: '+folder)
        if any(p.is_symlink() for p in (source/folder).rglob('*')):raise ValueError('Resolve symlinks before packaging: '+folder)
    dest.mkdir(parents=True)
    for folder in folders:
        shutil.copytree(source/folder,dest/folder,ignore=shutil.ignore_patterns('.git','__pycache__','*.pyc'))
    # Keep existing .meta GUIDs. New integration tools are added as source; Unity
    # generates their metas during the first clean import before final packing.
    shutil.copytree(ROOT/'simulation/unity/Assets/DiffExecSimulation',dest/'Assets/DiffExecSimulation',dirs_exist_ok=True)
    manifest_path=dest/'Packages/manifest.json';manifest=json.loads(manifest_path.read_text())
    lock_path=dest/'Packages/packages-lock.json';lock=json.loads(lock_path.read_text());pinned={}
    for name,spec in lock['dependencies'].items():
        if spec.get('source')!='git':continue
        revision=spec.get('hash','')
        if len(revision)!=40 or any(c not in '0123456789abcdef' for c in revision):raise ValueError('Missing Git revision: '+name)
        version=spec['version'].split('#',1)[0]+'#'+revision
        spec['version']=version
        if name in manifest['dependencies']:manifest['dependencies'][name]=version
        pinned[name]=revision
    manifest_path.write_text(json.dumps(manifest,indent=2)+'\n');lock_path.write_text(json.dumps(lock,indent=2)+'\n')
    scenes={str(p.relative_to(dest)):hashlib.sha256(p.read_bytes()).hexdigest() for p in (dest/'Assets/Scenes').glob('*.unity')}
    record={'schema_version':1,'editor_version':(dest/'ProjectSettings/ProjectVersion.txt').read_text().splitlines()[0].split(': ',1)[1],
            'git_packages':pinned,'scene_sha256':scenes,'stage':'prepared_not_yet_imported'}
    # A previous release already embeds pinned packages. Retain their provenance
    # and checksums so packaging can detect changes to any embedded source.
    if embed and pinned:
        embed_packages(source,dest,record)
    previous=source/'diff-exec-project.json'
    if previous.is_file():
        old=json.loads(previous.read_text())
        for name,info in old.get('embedded_git_packages',{}).items():
            if lock['dependencies'].get(name,{}).get('source')=='embedded':
                record['git_packages'][name]=old['git_packages'][name]
                record.setdefault('embedded_git_packages',{})[name]=info
    record['note']='7 Mesh and 5 Habitat-GS scenes. Use Vulkan for Gaussian rendering. First import may require network access.'
    (dest/'diff-exec-project.json').write_text(json.dumps(record,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'project':str(dest),'pinned_git_packages':pinned,'scene_count':len(scenes)},indent=2),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--project',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--embed-git-packages',action='store_true',help='Embed already resolved, pinned source packages instead of downloading Git repositories on first use')
    a=p.parse_args();prepare(a.project.resolve(),a.output.resolve(),a.embed_git_packages)

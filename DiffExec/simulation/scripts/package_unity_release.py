#!/usr/bin/env python3
"""Package a clean-imported project only after checking every scene against GT."""
import argparse
import hashlib
import json
from pathlib import Path
import zipfile

ROOT=Path(__file__).resolve().parents[2]


def sha256(path):
    digest=hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):digest.update(chunk)
    return digest.hexdigest()


def package(project,report,output):
    if output.exists():raise ValueError('Archive exists; use a new version/file')
    result=json.loads((report/'result.json').read_text())
    if not result['success']:raise ValueError('Clean import validation did not pass')
    from launch import SCENES
    if {row['scene'] for row in result['scenes']} != set(SCENES):
        raise ValueError('Validate all Mesh and 3DGS scenes before packaging')
    for name in ['MainScene', *SCENES.values()]:
        if not (project/'Assets/Scenes'/(name+'.unity')).is_file():
            raise ValueError('Missing scene: '+name)
    examples=ROOT/'simulation/examples';manifest=json.loads((examples/'manifest.json').read_text())
    for file in manifest['cases']:
        case=json.loads((examples/file).read_text());gt=json.loads((examples/Path(file).parent/'ground_truth.json').read_text())
        actual=json.loads((report/(case['scene']+'-fingerprint.json')).read_text())
        if actual['sceneSha256']!=gt['scene_sha256'] or actual['assetDependencyHash']!=gt['asset_dependency_hash']:
            raise ValueError('Release does not match frozen GT: '+case['id']+'; do not disable fingerprint checking')
    if result['editorVersion'] != '2022.3.60f1c1':
        raise ValueError('Unexpected Editor version')
    for source in (ROOT/'simulation/unity/Assets/DiffExecSimulation').rglob('*'):
        if source.suffix in ('.cs', '.shader') and sha256(source) != sha256(project/source.relative_to(ROOT/'simulation/unity')):
            raise ValueError('Unity integration source mismatch: '+source.name)
    files=[p for name in ('Assets','Packages','ProjectSettings') for p in (project/name).rglob('*') if p.is_file()]
    # Keep the reference views and attribution shipped with the 12-scene project.
    for folder in ('Inventory','Museum','Park','THIRD_PARTY'):
        base=project/folder
        if not base.is_dir() or base.is_symlink():
            raise ValueError('Missing release directory: '+folder)
        files.extend(p for p in base.rglob('*') if p.is_file())
    for folder, scene, count in [('Inventory','logistics_warehouse',132),
                                 ('Museum','science_museum',13), ('Park','city_park',16)]:
        if json.loads((project/folder/'scene-fingerprint.json').read_text()) != json.loads((report/(scene+'-fingerprint.json')).read_text()):
            raise ValueError('Outdated reference data: '+folder)
        if len(list((project/folder/'views').glob('*.jpg'))) != count:
            raise ValueError('Incomplete reference views: '+folder)
    for name in ('UnitySensors.LICENSE','ROS-TCP-Connector.LICENSE','Habitat-GS.LICENSE','UnityGaussianSplatting.LICENSE'):
        if not (project/'THIRD_PARTY'/name).is_file():
            raise ValueError('Missing attribution: '+name)
    if any(p.is_symlink() for p in files):raise ValueError('Unexpected symlink in release')
    metadata=json.loads((project/'diff-exec-project.json').read_text())
    for name in ['MainScene', *SCENES.values()]:
        path='Assets/Scenes/'+name+'.unity'
        if sha256(project/path) != metadata['scene_sha256'][path]:
            raise ValueError('Scene changed after preparation: '+name)
    lock=json.loads((project/'Packages/packages-lock.json').read_text())['dependencies']
    packages=json.loads((project/'Packages/manifest.json').read_text())['dependencies']
    for name,revision in metadata['git_packages'].items():
        embedded=metadata.get('embedded_git_packages',{}).get(name)
        if embedded:
            if lock[name]['source']!='embedded' or packages[name]!='file:'+name:raise ValueError('Embedded Git package source changed: '+name)
            for file,digest in embedded['artifact_sha256'].items():
                if sha256(project/'Packages'/name/file)!=digest:raise ValueError('Embedded Git package content changed: '+name+'/'+file)
        elif lock[name].get('hash')!=revision or not packages[name].endswith('#'+revision):
            raise ValueError('Git package pin changed during import: '+name)
    metadata.update(stage='clean_import_validated',
        gt_version=manifest['data_version'],gt_data_sha256=manifest['data_sha256'],validation=result,
        artifact_sha256={str(p.relative_to(project)):sha256(p) for p in sorted(files)})
    (project/'diff-exec-project.json').write_text(json.dumps(metadata,ensure_ascii=False,indent=2)+'\n');files.append(project/'diff-exec-project.json')
    output.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(output,'x',zipfile.ZIP_DEFLATED,compresslevel=3,allowZip64=True) as archive:
        for file in sorted(files):archive.write(file,'Diff-Exec-Unity-Project/'+str(file.relative_to(project)))
    with zipfile.ZipFile(output) as archive:
        bad=archive.testzip()
        if bad:raise ValueError('Corrupt ZIP member: '+bad)
    sidecar={'file':output.name,'bytes':output.stat().st_size,'sha256':sha256(output),
             'files':len(archive.infolist()),'editor_version':result['editorVersion'],'gt_version':manifest['data_version'],'gt_data_sha256':manifest['data_sha256'],
             'clean_import_validated':True,'offline_unity_dependencies':False}
    output.with_suffix('.json').write_text(json.dumps(sidecar,ensure_ascii=False,indent=2)+'\n');print(json.dumps(sidecar,indent=2))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--project',type=Path,required=True);p.add_argument('--report',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();package(a.project.resolve(),a.report.resolve(),a.output.resolve())

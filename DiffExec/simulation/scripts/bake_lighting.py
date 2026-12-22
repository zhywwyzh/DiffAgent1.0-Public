#!/usr/bin/env python3
"""Stage CC0 detail models and bake selected environments in a closed Unity project."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

from install_unity import RUNTIME_FILES
from prepare_pbr import CONFIG, ENVIRONMENTS, ROOT, cached


def stage_details(project):
    dest = project / 'Assets/DiffExecDetails'
    dest.mkdir(exist_ok=True)
    for name, meta in json.loads((CONFIG / 'detail_sources.json').read_text()).items():
        target = dest / name
        if target.exists():
            if hashlib.sha256(target.read_bytes()).hexdigest() != meta['sha256']:
                raise ValueError(f'Existing model or texture has changed: {target}')
            continue
        shutil.copyfile(cached(name, meta), target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--editor', type=Path, required=True)
    parser.add_argument('--scene', action='append', choices=ENVIRONMENTS)
    parser.add_argument('--details-only', action='store_true')
    args = parser.parse_args()
    project = args.project.resolve()
    if not (project / 'Assets/Scenes/MainScene.unity').is_file():
        parser.error('Expected the prepared Unity project')
    if (project / 'Temp/UnityLockfile').exists():
        parser.error('Close this project before baking')
    for name in RUNTIME_FILES:
        path = Path('Assets/DiffExecSimulation') / name
        if not (project/path).is_file() or (project/path).read_bytes() != (ROOT/'simulation/unity'/path).read_bytes():
            parser.error(f'Run install_unity.py --update-sensors first to update {name}')
    stage_details(project)
    command = [str(args.editor.resolve()), '-batchmode', '-force-glcore',
               '-projectPath', str(project), '-quit', '-executeMethod']
    if args.details_only:
        subprocess.run([*command, 'DiffExecDetailImporter.Run'], check=True)
        return
    for scene in args.scene or ENVIRONMENTS:
        log = project / 'Logs' / ('DiffExecBake-' + scene + '.log')
        log.parent.mkdir(exist_ok=True)
        print(f'Baking {scene} in a scene copy. Log: {log}', flush=True)
        subprocess.run([*command, 'DiffExecBake.Run', '-diffVlnScene', scene,
                        '-logFile', str(log)], check=True)
        if 'DIFF_BAKE complete' not in log.read_text(errors='replace'):
            raise RuntimeError(f'Bake incomplete. Inspect {log}')


if __name__ == '__main__':
    main()

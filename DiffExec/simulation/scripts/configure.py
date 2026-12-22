#!/usr/bin/env python3
"""Create a first-run config without overwriting user settings."""
from pathlib import Path
import argparse

ROOT = Path(__file__).resolve().parents[2]


def create(dest, editor, project, image):
    paths = [p.expanduser().resolve() for p in (editor, project)]
    if not paths[0].is_file() or not (paths[1] / 'ProjectSettings/ProjectVersion.txt').is_file():
        raise ValueError('请确认 Editor/Unity 和工程根目录，未写入配置。')
    values = dict(UNITY_EDITOR=str(paths[0]), UNITY_PROJECT=str(paths[1]), SIMULATION_IMAGE=image)
    if any('\n' in v or '\r' in v for v in values.values()):
        raise ValueError('配置值不能包含换行')
    template = (ROOT / 'docker/.env.unity.example').read_text().splitlines()
    with dest.open('x') as file:
        for line in template:
            key = line.partition('=')[0]
            print(key + '=' + values[key] if key in values else line, file=file)
    print('已创建', dest, '。下一步运行 bash scripts/start_diff_exec.sh --env unity --doctor')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--editor', type=Path, default=ROOT.parent/'Unity/Editor/Unity')
    parser.add_argument('--project', type=Path, default=ROOT.parent/'Diff-Exec-Unity-Project')
    parser.add_argument('--image', default='diff-exec-simulation:developer-v1.1-sim12')
    args = parser.parse_args()
    try:
        create(ROOT/'docker/.env.unity', args.editor, args.project, args.image)
    except FileExistsError:
        raise SystemExit('docker/.env.unity 已存在，未覆盖。请直接检查或编辑该文件。')
    except (OSError, ValueError) as error:
        raise SystemExit(str(error))

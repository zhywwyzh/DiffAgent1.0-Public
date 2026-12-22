"""Run exactly one validated case using the current launcher's container and Editor."""
from datetime import datetime
import json
from pathlib import Path
import re
import subprocess
import sys

EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'


def selected(case_id):
    if not re.fullmatch(r'[a-z_]+_[0-9]{3}', case_id):
        raise ValueError('无效样例编号，例如 office_029')
    path = f'cases/{case_id}/case.json'
    manifest = json.loads((EXAMPLES/'manifest.json').read_text())
    if path not in manifest['cases']:
        raise ValueError('找不到样例，使用 python3 simulation/examples/run.py list 查看编号')
    case = json.loads((EXAMPLES/path).read_text())
    if case['id'] != case_id:
        raise ValueError('样例编号与文件内容不一致')
    return case


def run_single(session):
    a = session.a
    case = selected(a.case)
    if a.scene != case['scene']:
        raise ValueError('指定场景与样例不匹配，请移除 --scene')
    if a.editor_mode != 'batch':
        raise ValueError('单例模式要求 --editor-mode batch')
    if any(session.active(k) for k in ('sim','vln','editor','model')) or any(
            session.port_in_use(port) for port in (a.master_port, a.tcp_port)):
        raise RuntimeError('已有会话或端口占用。先在原会话 /stop，确认后 /quit。未关闭任何组件。')
    if not a.project:
        raise RuntimeError('请设置 UNITY_PROJECT。')
    # Check before starting dependencies. ensure_editor rechecks and cleans up at launch.
    session.check_project_lock(Path(a.project).expanduser().resolve())
    dest = (a.results or EXAMPLES.parents[2]/'results').expanduser().resolve()
    out = dest / (case['id'] + '-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    print('样例', case['id'], '场景', a.scene, '结果目录', out, flush=True)
    subprocess.run([sys.executable, str(EXAMPLES/'run.py'), 'validate'], check=True, stdout=subprocess.DEVNULL)
    session.ensure_container()
    try:
        session.ensure_model(allow_start=True)
        session.ensure_editor()
        cmd = [sys.executable, str(EXAMPLES/'run.py'), 'run', '--case', case['id'],
               '--output-mode', a.output_mode,
               '--profile',session.profile,'--seed',str(session.seed),
               '--master-port', str(a.master_port), '--tcp-port', str(a.tcp_port),
               '--container', session.container, '--project', str(Path(a.project).expanduser().resolve()),
               '--editor-output', str(session.editor_output), '--editor-log', str(session.editor_log),
               '--model-url', a.model_url, '--install', a.install, '--output', str(out)]
        result = subprocess.run(cmd)
        if result.returncode == 0 or (out/'summary.json').is_file():
            data = json.loads((out/'summary.json').read_text())
            print('独立评分', data['passed'], '/', data['attempted'], '详见', out/'summary.json')
        if result.returncode:
            raise RuntimeError(f'单例未通过，退出码 {result.returncode}。查看终端报错及结果目录内的 evaluation.json。不会自动重试。')
    finally:
        # The runner owns its own backend. Only release processes this call started.
        if hasattr(session, 'editor_process'):
            session.stop_editor()
        if hasattr(session, 'model_process'):
            session.stop_model()

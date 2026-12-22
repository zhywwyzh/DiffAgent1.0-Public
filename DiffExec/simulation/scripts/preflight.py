"""Read-only host checks and a bounded, local diagnostic export."""
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import zipfile


def output(*args):
    return subprocess.run(args, stdout=subprocess.PIPE, check=True,
                          text=True, timeout=12).stdout.strip()


def inspect_session(session, scene_name):
    a = session.a
    failures = []

    def test(label, passed, hint):
        if not passed:
            failures.append(label)
        print(('[通过] ' if passed else '[失败] ') + label + ('' if passed else '。' + hint))

    test('Docker 服务与当前账户权限', output('docker', 'info', '--format', '{{.ServerVersion}}'),
         '检查 docker version，确认普通用户能访问 Server。')
    image = output('docker', 'image', 'inspect', '--format', '{{.Id}}', a.image)
    test('本地镜像 ' + a.image, image, '先 docker load 导入 developer 归档，再核对 SIMULATION_IMAGE。')
    current = session.container_info()
    if current is not None:
        test('已有容器镜像', image == current['Image'], '旧容器使用不同镜像。请改用新的 --container 名称。')
    project = Path(a.project).expanduser()
    binary = Path(a.editor).expanduser()
    executable = binary.is_absolute() and binary.is_file() and os.access(binary, os.X_OK)
    test('UNITY_EDITOR 可执行路径', executable, '填写 Editor/Unity 的绝对路径。')
    if executable:
        version = output(str(binary), '-version')
        test('Editor 2022.3.60f1c1', version == '2022.3.60f1c1',
             '检查 UNITY_EDITOR 路径、版本和运行库。')
    version_file = project / 'ProjectSettings/ProjectVersion.txt'
    test('UNITY_PROJECT 与工程版本', project.is_absolute() and version_file.is_file()
         and 'm_EditorVersion: 2022.3.60f1c1' in version_file.read_text().splitlines()
         and (project/'Packages/manifest.json').is_file(), '选择直接包含 Assets、Packages、ProjectSettings 的目录。')
    test('场景 ' + a.scene, all((project/'Assets/Scenes'/(s+'.unity')).is_file()
                              for s in ['MainScene', scene_name]), '检查工程是否完整，场景是否配套。')
    try:
        stale = session.check_project_lock(project)
    except (OSError, RuntimeError) as error:
        test('工程锁', False, str(error))
    else:
        test('工程锁', True, '')
        if stale:
            print(f'[信息] 发现残留工程锁 {stale}，启动 Editor 或执行 --stop 时会自动清理。')
    test('图形桌面', os.environ.get('DISPLAY'), '在已登录图形桌面的终端执行。')
    if a.install == 'local':
        test('本地编译标记', has_build_marker(session.container, current), '先构建本地版本，或选择 --install prebuilt。')
    else:
        print('[信息] 安装模式', a.install, '。未启动容器，不校验卷内二进制。')
    for port in (a.master_port, a.tcp_port):
        test(f'端口 {port} 空闲', not session.port_in_use(port), '先用 --status 确认本会话是否正在运行。')
    if session.model_ready():
        print('[通过] 模型健康接口。此检查未验证工具调用与图片回答。')
    elif a.model_script:
        test('模型自启脚本（未执行）', Path(a.model_script).expanduser().is_file(), '检查 MODEL_START_SCRIPT 路径。')
    else:
        test('模型健康接口', False, '在另一个终端启动模型，检查 MODEL_URL 及端口。')
    if failures:
        raise RuntimeError(f'{len(failures)} 项未通过，请修正后重试 --doctor')
    print('启动前检查通过。真实观测和地图将在启动后检查。')


def has_build_marker(container, current):
    # docker cp to stdout is a read-only archive, also available for stopped containers.
    if current is None:
        return False
    subprocess.run(['docker', 'cp', container + ':/build/.diff-exec-build-complete', '-'],
                   check=True, stdout=subprocess.DEVNULL, timeout=10)
    return True


def redact(text):
    text = re.sub(r'(?i)^.*(?:token|secret|passw(?:or)?d|authorization|api[_-]?key|cookie|bearer|private key|serial number|license key|user id|machine id|organization id|base64,|https?://\S+@).*$', '[已隐藏]', text, flags=re.M)
    text = text.replace(str(Path.home()), '~')
    text = re.sub(r'/home/[^/\s]+/', '/home/user/', text)
    return re.sub(r'[\w.+-]+@[\w.-]+\.[a-zA-Z]+', '[邮箱]', text)


def export_logs(session, folder):
    folder = folder.expanduser()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / datetime.now().strftime('diff-exec-%Y%m%d-%H%M%S-%f.zip')
    count = 0
    with zipfile.ZipFile(path, 'x', zipfile.ZIP_DEFLATED) as archive:
        for name in ('sim.log', 'vln.log', 'unity-editor.log', 'model.log'):
            log = session.directory / name
            if not log.is_file() or log.is_symlink():
                continue
            with log.open('rb') as stream:
                stream.seek(max(0, log.stat().st_size-512*1024))
                if stream.tell():
                    stream.readline()
                content = stream.read(512*1024).decode()
            archive.writestr(name, redact(content))
            count += 1
        archive.writestr('info.json', json.dumps(dict(logs=count, container=session.container,
            requested_scene=session.a.scene, requested_install=session.a.install), indent=2))
    print(f'{count} 份本地日志尾部已导出至 {path}。可能包含指令等个人信息，分享前请人工检查。')

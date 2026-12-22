#!/usr/bin/env python3
"""Read-only localhost view of a Unity session. The host uses Linux pidfds
(Python 3.9+). ROS stays in Docker.
"""
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import argparse
import base64
import json
import math
import os
import select
import socket
import subprocess
import sys
import threading
import time

from launch import Session, add_port_arguments, process_identity


class Feed:
    def __init__(self):
        self.lock = threading.Lock()
        self.samples = {}
        self.path = deque(maxlen=1600)
        self.frames = deque(maxlen=60)

    def put(self, key, item):
        with self.lock:
            now = time.monotonic()
            self.samples[key] = (now, item)
            if key == 'rgb':
                self.frames.append(now)
            elif key == 'pose':
                x, y = item[:2]
                if not self.path or math.hypot(self.path[-1][0]-x, self.path[-1][1]-y) >= .025:
                    self.path.append((x, y))

    def read(self):
        with self.lock:
            now = time.monotonic()
            values = {k: v for k, (_, v) in self.samples.items()}
            ages = {k: round(now-t, 3) for k, (t, _) in self.samples.items()}
            ages_ok = all(k in ages and ages[k] < 1 for k in ('rgb', 'pose'))
            times = [t for t in self.frames if now - t < 2]
            hz = (len(times)-1) / (times[-1]-times[0]) if len(times)>1 and times[-1]>times[0] else 0
            values.update(live=ages_ok, age=ages, trajectory=list(self.path), fps=round(hz, 1))
            return values


def viewer_handler(port, feed):
    html = Path(__file__).with_name('viewer.html').read_bytes()

    class Handler(BaseHTTPRequestHandler):
        # Flush headers and frame together to avoid a delayed ACK on loopback.
        wbufsize = 1024 * 1024

        def do_GET(self):
            if self.headers.get('Host') not in (f'127.0.0.1:{port}',f'localhost:{port}'):
                return self.send_error(403)
            if self.path == '/':
                body, mime = html, 'text/html; charset=utf-8'
            elif self.path == '/frame':
                body, mime = json.dumps(feed.read()).encode(), 'application/json'
            else:
                return self.send_error(404)
            self.send_response(200)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control','no-store')
            self.send_header('Cross-Origin-Resource-Policy','same-origin')
            self.send_header('X-Frame-Options','DENY')
            self.send_header('Content-Security-Policy', "default-src 'none'; connect-src 'self'; img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'")
            self.end_headers()
            self.wfile.write(body)

        def log_request(self, code='-', size='-'):
            if code != 200:
                super().log_request(code, size)

    return Handler


def serve(port, raw=False):
    import rospy
    from nav_msgs.msg import Odometry
    from sensor_msgs.msg import CompressedImage
    from std_msgs.msg import String

    feed = Feed()

    def pose(msg):
        p, q = msg.pose.pose.position, msg.pose.pose.orientation
        yaw = math.degrees(math.atan2(2*(q.w*q.z+q.x*q.y), 1-2*(q.y*q.y+q.z*q.z)))
        feed.put('pose', [round(x, 4) for x in (p.x,p.y,p.z,yaw)])

    def rgb(msg):
        feed.put('rgb', [msg.header.stamp.to_sec(),base64.b64encode(msg.data).decode()])

    if raw:
        import cv2
        import numpy as np
        from sensor_msgs.msg import Image
        def lossless(msg):
            if msg.encoding != 'rgb8' or msg.step != 3*msg.width:
                return
            image = np.frombuffer(msg.data, np.uint8).reshape(msg.height, msg.width, 3)
            ok, png = cv2.imencode('.png', image[:, :, ::-1], [cv2.IMWRITE_PNG_COMPRESSION, 1])
            if ok:
                feed.put('mime', 'image/png')
                feed.put('rgb', [msg.header.stamp.to_sec(), base64.b64encode(png).decode()])
        camera = ('/simulation/rgb/raw', Image, lossless)
    else:
        camera = ('/simulation/rgb/compressed', CompressedImage, rgb)

    closed, wake = socket.socketpair()
    with closed, wake, ThreadingHTTPServer(('127.0.0.1',port), viewer_handler(port, feed)) as server:
        rospy.init_node('diff_exec_viewer', anonymous=True, disable_signals=True)
        rospy.on_shutdown(lambda: wake.shutdown(socket.SHUT_WR))
        subs = [
            rospy.Subscriber(*camera, queue_size=1, buff_size=2**21),
            rospy.Subscriber('/drone_0_visual_slam/odom', Odometry, pose, queue_size=1),
            rospy.Subscriber('/simulation/scene', String, lambda m: feed.put('scene', m.data), queue_size=1),
            rospy.Subscriber('/monitor/task_outcome', String, lambda m: feed.put('task', m.data), queue_size=1),
        ]
        print(f'用浏览器打开 http://127.0.0.1:{port}/ ，按 Ctrl+C 仅关闭预览。', flush=True)
        try:
            # The host owns stdin. Either its EOF or ROS shutdown wakes the server.
            while not rospy.is_shutdown():
                ready, _, _ = select.select([sys.stdin, closed, server], [], [])
                if sys.stdin in ready or closed in ready:
                    break
                server.handle_request()
        finally:
            for sub in subs:
                sub.unregister()
            rospy.signal_shutdown('Viewer closed')


def snapshot(port, dest):
    import urllib.request
    local = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with local.open(f'http://127.0.0.1:{port}/frame') as res:
        data = json.load(res)
    if not data['live']:
        raise RuntimeError('画面或里程计已断流，未保存旧帧。')
    stamp, raw = data.pop('rgb')
    data['image_stamp'] = stamp
    dest.mkdir(parents=True,exist_ok=False)
    suffix = '.png' if data.get('mime') == 'image/png' else '.jpg'
    (dest/('camera'+suffix)).write_bytes(base64.b64decode(raw,validate=True))
    for index, item in enumerate(data.pop('nr', []), 1):
        (dest/(f'nr-{index}'+suffix)).write_bytes(base64.b64decode(item,validate=True))
    (dest/'state.json').write_text(json.dumps(data, indent=2, ensure_ascii=False))
    print(dest, data['pose'], data['fps'], 'Hz')


def viewer_command(session):
    args = session.a
    path = session.directory / 'sim.json'
    if not path.is_file():
        raise RuntimeError('本目录没有启动中的仿真后端，请先启动 Unity 会话。')
    # The container may have been created with different ports. Use the live
    # session's registration for the ownership probe and the Viewer process.
    record = json.loads(path.read_text())
    args.scene = record['scene']
    if args.master_port is None:
        args.master_port = record['master_port']
    if args.tcp_port is None:
        args.tcp_port = record['tcp_port']
    backend = session.active('sim')
    if not backend:
        raise RuntimeError('仿真后端已退出，请先启动 Unity 会话。')
    session.check_backend(backend)
    cmd = [*session.exec_prefix(), '-i', session.container, '/usr/local/bin/diff-exec-entrypoint',
           'python3', 'simulation/scripts/viewer.py', '--serve', '--port', str(args.port)]
    if record.get('profile','baseline') != 'baseline':
        cmd.append('--raw')
    return backend, cmd


def view(session):
    backend, cmd = viewer_command(session)
    # Linux pidfds wake on process exit, including when no frames are arriving.
    pid = backend['host_pid']
    with os.fdopen(os.pidfd_open(pid), 'rb', buffering=0) as sim:
        if process_identity(pid) != backend['host_start_ticks']:
            raise RuntimeError('仿真后端进程与当前会话记录不符。')
        helper = None
        child = subprocess.Popen(cmd, stdin=subprocess.PIPE, start_new_session=True)
        try:
            with os.fdopen(os.pidfd_open(child.pid), 'rb', buffering=0) as viewer:
                if session.a.nr_port is None:
                    select.select([sim, viewer], [], [])
                else:
                    helper = subprocess.Popen([
                        str(session.a.nr_runtime.expanduser()), str(Path(__file__).resolve().with_name('viewer_nr.py')),
                        '--source-port',str(session.a.port),'--port',str(session.a.nr_port)
                    ],start_new_session=True)
                    with os.fdopen(os.pidfd_open(helper.pid), 'rb', buffering=0) as nr:
                        ready, _, _ = select.select([sim, viewer, nr], [], [])
                        if nr in ready:
                            raise RuntimeError('DLSS-NR 预览进程退出，请检查本机运行库和端口。')
        except KeyboardInterrupt:
            print('正在关闭预览。', file=sys.stderr)
        finally:
            if helper is not None:
                helper.terminate()
                helper.wait()
            child.stdin.close()
            code = child.wait()
        if code:
            raise RuntimeError(f'预览进程退出，退出码 {code}。请检查上方错误和预览端口。')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--port', type=int, default=8765, help='Viewer HTTP port (default 8765)')
    # Omitted ROS ports are taken from the active backend registration.
    add_port_arguments(p, master_port=None, tcp_port=None)
    p.add_argument('--container')
    p.add_argument('--install', choices=['auto', 'local', 'prebuilt'],
                   default=os.environ.get('SIMULATION_INSTALL', 'auto'))
    p.add_argument('--snapshot',type=Path)
    p.add_argument('--nr-port', type=int, help='Also show host-side neural comparison on this port')
    p.add_argument('--nr-runtime', type=Path, default=Path('~/workspace/Edinburgh-DLSS/python-nr'))
    p.add_argument('--raw', action='store_true', help=argparse.SUPPRESS)
    p.add_argument('--serve', action='store_true', help=argparse.SUPPRESS)
    a = p.parse_args()
    if not 1024 <= a.port <= 65535:
        p.error('端口范围 1024 到 65535')
    if a.nr_port is not None and (not 1024 <= a.nr_port <= 65535 or a.nr_port == a.port or a.snapshot):
        p.error('--nr-port 需要独立的预览端口，不能用于 --snapshot')
    if a.snapshot:
        return snapshot(a.port,a.snapshot)
    if a.serve:
        return serve(a.port,a.raw)
    view(Session(a))


if __name__=='__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        raise SystemExit(str(exc))

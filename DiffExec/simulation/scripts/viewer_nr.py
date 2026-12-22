#!/usr/bin/env python3
"""Optional host-side, same-frame comparison for an existing Diff-Exec viewer.

Run with Edinburgh-DLSS/python-nr, which sets cwd, CUDA and the dlssnr module.
Only the local preview receives enhanced frames. No ROS publishers or subscribers.
"""
import argparse
import base64
import ctypes as C
from http.client import HTTPConnection, HTTPException
import io
import json
import socket
import sys
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

from viewer import viewer_handler


class Renderer:
    def __init__(self):
        import torch
        from dlssnr.frontend.pipeline import FramePipeline
        from dlssnr.small_deployment import load_native_model

        torch.set_num_threads(2)
        self.resolve = C.CDLL('./bin/resolve.so').resolve
        self.resolve.argtypes = [C.c_void_p]*3 + [C.c_int]*3 + [C.c_float, C.c_void_p]
        self.pipe = FramePipeline(model='legacy71', precision='fp8', seed=5,
                                  weights=load_native_model('model/legacy71.pt', model='legacy71'),
                                  valid_width=640, valid_height=480)
        self.pipe.current.fill_(0.5)
        self.pipe.current[:, :, 3].fill_(1)
        self.pipe.run(validate=True)
        if not torch.isfinite(self.pipe.valid_rgb()).all().item():
            raise RuntimeError('DLSS-NR 预热失败，输出含非有限值。')

    def render(self, encoded):
        import numpy as np
        import torch
        from PIL import Image

        with Image.open(io.BytesIO(encoded)) as image:
            if image.size != (640, 480):
                raise ValueError('此实验只支持 640 × 480 相机。')
            rgba = np.array(image.convert('RGBA'))
        with torch.inference_mode():
            source = torch.from_numpy(rgba).cuda()
            results = self._passes(source, 4)
            # Separate low-light control. Keep the four NR comparisons ungraded.
            rgb = source[:, :, :3].float() / 255
            mean = rgb.mean(2, keepdim=True)
            lifted = ((mean + (rgb - mean)*1.12)*2/(1 + mean)).clamp(0, 1)
            soft = torch.nn.functional.avg_pool2d(lifted.permute(2, 0, 1), 3, 1, 1,
                                                  count_include_pad=False).permute(1, 2, 0)
            source[:, :, :3] = ((0.68*lifted + 0.32*soft)*255).round().byte()
            results.extend(self._passes(source, 1, strength=0.84))
            frames = torch.stack(results).cpu().numpy()
        return [Image.fromarray(frame).convert('RGB') for frame in frames]

    def _passes(self, source, count, strength=0.90):
        import torch

        p = self.pipe
        p.current.copy_(source).mul_(1/255.)
        outputs = []
        for i in range(count):
            if i:
                # Re-evaluate the raw result, without intermediate JPEG compression.
                p.current.copy_(p.valid_rgba()).clamp_(0, 1)
                p.current[:, :, 3].fill_(1)
            p.run(validate=False)
            out = torch.empty_like(source)
            error = self.resolve(source.data_ptr(), p.output.data_ptr(), out.data_ptr(),
                                 640, 480, p.output.shape[1], 0.72 if i else strength,
                                 torch.cuda.current_stream().cuda_stream)
            if error:
                raise RuntimeError(f'CUDA resolve error {error}')
            outputs.append(out)
        return outputs


def encode(image, lossless=False):
    data = io.BytesIO()
    if lossless:
        image.save(data, 'PNG', compress_level=1)
    else:
        image.save(data, 'JPEG', quality=96, subsampling=0)
    return base64.b64encode(data.getvalue()).decode('ascii')


class ComparisonFeed:
    def __init__(self, port, renderer):
        self.port = port
        self.renderer = renderer
        self.lock = threading.Lock()

    def read(self):
        # Only one request may use the mutable CUDA buffers at a time.
        with self.lock:
            return self._read()

    def _request(self):
        connection = HTTPConnection('127.0.0.1', self.port, timeout=1)
        try:
            connection.connect()
            # Fit the base64 JPEG plus trajectory without a receive-window stall.
            connection.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 512 * 1024)
            connection.request('GET', '/frame')
            with connection.getresponse() as response:
                if response.status != 200:
                    raise HTTPException(f'Viewer HTTP {response.status}')
                return json.load(response)
        finally:
            connection.close()

    def _read(self):
        start = time.monotonic()
        try:
            data = self._request()
            if data['live']:
                raw = base64.b64decode(data['rgb'][1], validate=True)
                data['nr'] = [encode(image, data.get('mime') == 'image/png') for image in self.renderer.render(raw)]
                elapsed = time.monotonic() - start
                data['age'] = {key: age + elapsed for key, age in data['age'].items()}
                data['live'] = max(data['age']['rgb'], data['age']['pose']) < 1
            return data if data['live'] else {'live': False}
        except (OSError, HTTPException, ValueError, KeyError, RuntimeError) as exc:
            print(f'预览中断 {exc}', file=sys.stderr)
            return {'live': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-port', type=int, default=8765)
    parser.add_argument('--port', type=int, default=8766)
    args = parser.parse_args()
    if not (1024 <= args.port <= 65535 and 1024 <= args.source_port <= 65535
            and args.port != args.source_port):
        parser.error('需要两个不同的端口，范围 1024 到 65535。')
    if not Path('bin/resolve.so').is_file():
        parser.error('请用 ~/workspace/Edinburgh-DLSS/python-nr "$PWD/simulation/scripts/viewer_nr.py" 启动。')
    feed = ComparisonFeed(args.source_port, Renderer())
    with ThreadingHTTPServer(('127.0.0.1', args.port), viewer_handler(args.port, feed)) as server:
        print(f'本机 DLSS-NR 对比 http://127.0.0.1:{args.port}/  Ctrl+C 退出。', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()

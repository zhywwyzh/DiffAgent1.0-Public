#!/usr/bin/env python3
"""Check the local reference server through HTTP. No ROS or flight requests."""
import argparse
import base64
import json
from pathlib import Path
import urllib.request

PHOTO = Path(__file__).resolve().parents[1] / 'examples/cases/office_027/start.jpg'


def check(port):
    root = f'http://127.0.0.1:{port}'
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(path, payload=None):
        data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode()
        req = urllib.request.Request(root + path, data, {'Content-Type': 'application/json'})
        with client.open(req) as response:
            return json.load(response)

    def chat(content, **kwargs):
        data = dict(model='qwen35-2b', messages=[dict(role='user', content=content)],
                    max_tokens=128, temperature=0, cache_prompt=False, **kwargs)
        result = request('/v1/chat/completions', data)
        return result['choices'][0]['message']

    request('/health')
    names = [item['id'] for item in request('/v1/models')['data']]
    if 'qwen35-2b' not in names:
        raise ValueError('模型名称不匹配，预期 qwen35-2b。请检查服务端口及 --alias。')
    print('[通过] HTTP 与模型名称', names)
    tool = dict(name='get_label', description='Return the requested numeric label.',
                parameters=dict(type='object', properties={'id': dict(type='integer')},
                                required=['id'], additionalProperties=False))
    message = chat('Call get_label with id 17.', tools=[dict(type='function', function=tool)],
                   tool_choice='required', parallel_tool_calls=False)
    calls = message['tool_calls']
    if (len(calls) != 1 or calls[0]['function']['name'] != 'get_label' or
            json.loads(calls[0]['function']['arguments']) != {'id': 17}):
        raise ValueError('工具调用结构或参数不符，请检查 Jinja 模板与 reasoning off。')
    print('[通过] 工具调用 get_label(17)')
    url = 'data:image/jpeg;base64,' + base64.b64encode(PHOTO.read_bytes()).decode()
    text = json.loads(PHOTO.with_name('case.json').read_text())['steps'][0]['instruction']
    answers = json.loads(PHOTO.with_name('ground_truth.json').read_text())['accepted_answers']
    result = chat([dict(type='image_url', image_url=dict(url=url)), dict(type='text', text=text)])
    answer = result['content']
    if not isinstance(answer, str):
        raise ValueError('图片回答须为文本，请检查 mmproj 和服务日志。')
    answer = answer.strip().strip('。！.!,，')
    if not answer:
        raise ValueError('没有图片回答，请检查 mmproj 和服务日志。')
    print('[通过] 收到图片回答', answer)
    if answer not in answers:
        raise ValueError(f'图片接口有响应，回答未命中参考答案 {answers}。请查看 {PHOTO} 并核对权重。')
    print('[通过] office_027 参考答案匹配')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', default=2231, type=int)
    args = parser.parse_args()
    try:
        check(args.port)
    except (OSError, ValueError, IndexError, KeyError, TypeError) as exc:
        raise SystemExit(f'[失败] {exc}\n请检查模型终端及 127.0.0.1:{args.port}。')

#!/usr/bin/env bash
set -euo pipefail
base=${DIFF_EXEC_ROOT:-$(cd "$(dirname "$0")/../../.." && pwd)}
bin="$base/llama.cpp/build-diff-exec/bin"
dir="$base/models/qwen3.5-2b"
[[ -x "$bin/llama-server" && ! -L "$base/llama.cpp" ]] || { echo '请先执行 bash simulation/model/setup.sh' >&2; exit 1; }
for name in Qwen3.5-2B-Q8_0.gguf mmproj-BF16.gguf; do
    [[ -s "$dir/$name" ]] || { echo "缺少模型文件 $dir/$name。请检查下载和目录层级。" >&2; exit 1; }
done
port=${MODEL_PORT:-2231}
python3 - "$port" "$(dirname "$0")/../examples" <<'CHECK'
import sys

sys.path.insert(0, sys.argv[2])
from tcp_ports import listening

try:
    port = int(sys.argv[1])
    if not 1024 <= port <= 65535:
        raise ValueError
except ValueError:
    raise SystemExit('MODEL_PORT 应为 1024 到 65535 的整数。')
if listening(port):
    raise SystemExit(f'端口 {port} 已在使用。若模型已经启动，请在另一个终端运行 python3 simulation/model/check.py --port {port} 检查。')
CHECK
if command -v nvidia-smi >/dev/null; then
    echo '当前空闲显存如下。若出现 CUDA out of memory，请先释放自己占用的显存再重试。'
    nvidia-smi --query-gpu=name,memory.free --format=csv
else
    echo '未找到 nvidia-smi，请检查 NVIDIA 驱动。' >&2
    exit 1
fi
(cd "$dir" && sha256sum -c - <<'HASH'
1b04acba824817554f4ce23639bc8495ff70453b8fcb047900c731521021f2c1  Qwen3.5-2B-Q8_0.gguf
f17196c0d8fc756bc65be60075bd4a359917eee8a438505639511727c585d3c2  mmproj-BF16.gguf
HASH
)
export LD_LIBRARY_PATH="$bin${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
exec "$bin/llama-server" -m "$dir/Qwen3.5-2B-Q8_0.gguf" --mmproj "$dir/mmproj-BF16.gguf" \
  --host 127.0.0.1 --port "$port" --alias qwen35-2b \
  --jinja --reasoning off -c 8192 -np 1 -ngl 99 --cache-ram 0

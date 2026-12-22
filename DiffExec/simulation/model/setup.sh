#!/usr/bin/env bash
# Build a pinned upstream server without changing an existing checkout.
set -euo pipefail
base=${DIFF_EXEC_ROOT:-$(cd "$(dirname "$0")/../../.." && pwd)}
src="$base/llama.cpp"
rev=d4adfb478e8f217a971686ed37a8cedd7c9cc7dd
jobs=${BUILD_JOBS:-4}
[[ $jobs =~ ^[1-9][0-9]*$ ]] || { echo 'BUILD_JOBS 须为正整数' >&2; exit 2; }
if ! nvcc=$(command -v "${CUDACXX:-nvcc}") || [[ ! -x $nvcc ]]; then
    echo '找不到 nvcc。请安装 CUDA Toolkit，或将 CUDACXX 设为 nvcc 绝对路径。' >&2
    exit 1
fi
arch=${CUDA_ARCH:-$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader | tr -d '. ' | sort -u | paste -sd ';' -)}
[[ $arch =~ ^[0-9]+(\;[0-9]+)*$ ]] || { echo '无法识别 GPU，检查 nvidia-smi 或设置 CUDA_ARCH（例如 89）' >&2; exit 1; }
if [[ ! -e "$src" && ! -L "$src" ]]; then
    mkdir -p "$base"
    tmp=$(mktemp -d "$base/.fetch-llama-XXXXXXXX")
    trap 'rm -rf -- "$tmp"' EXIT
    git init -q "$tmp"
    repo=${LLAMA_REPOSITORY:-https://github.com/LXX3123/llama.cpp.git}
    if ! git -C "$tmp" fetch --depth 1 "$repo" "$rev"; then
        echo "无法获取固定提交 $rev，请检查网络和仓库访问权限。" >&2
        exit 1
    fi
    git -C "$tmp" checkout -q --detach "$rev"
    mv -Tn "$tmp" "$src"
fi
if [[ -L "$src" || ! -d "$src/.git" ]]; then
    echo "需要独立的 llama.cpp Git 工作区，已有路径未覆盖：$src" >&2
    exit 1
fi
head=$(git -C "$src" rev-parse HEAD)
changes=$(git -C "$src" status --porcelain --untracked-files=normal)
if [[ $head != "$rev" || -n $changes ]]; then
    echo "需要干净且固定为 $rev 的 $src，已有目录未覆盖。请使用独立根目录。" >&2
    exit 1
fi
build="$src/build-diff-exec"
cmake -S "$src" -B "$build" -DCMAKE_BUILD_TYPE=Release -DGGML_CUDA=ON \
    -DCMAKE_CUDA_COMPILER="$nvcc" -DCMAKE_CUDA_ARCHITECTURES="$arch" \
    -DCMAKE_BUILD_RPATH_USE_ORIGIN=ON -DLLAMA_BUILD_UI=OFF -DLLAMA_USE_PREBUILT_UI=OFF \
    -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_BUILD_TESTS=OFF
cmake --build "$build" --target llama-server --parallel "$jobs"
"$build/bin/llama-server" --version
echo "完成。使用 bash simulation/model/start.sh 启动模型。"

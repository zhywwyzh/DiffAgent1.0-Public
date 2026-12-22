#!/usr/bin/env bash
# Conditionally repair a user-owned extracted Editor, never the host libraries.
set -euo pipefail
[[ $# = 2 ]] || { echo '用法: bash simulation/scripts/editor_compat.sh check|apply|undo /路径/Editor/Unity' >&2; exit 2; }
editor=$(realpath "$2")
[[ -x $editor && $editor == */Editor/Unity ]] || { echo '必须指定 Editor/Unity 可执行文件' >&2; exit 2; }
dir=$(dirname "$editor")
record="$dir/diff-exec-compat-v1"
libs=(libxml2.so.2 libicuuc.so.66 libicudata.so.66)
missing() { LC_ALL=C ldd "$editor" | awk '/not found/{print $1}'; }
cd "$dir"
case "$1" in
  check) errors=$(missing); [[ -z "$errors" ]] || { echo "缺少 $errors"; exit 1; }; exec "$editor" -version ;;
  undo)
    [[ -f $record/SHA256SUMS ]] || { echo '未发现本工具的安装记录'; exit 1; }
    sha256sum --check "$record/SHA256SUMS"
    rm -- "${libs[@]}"
    mv -T "$record" "$record.removed-$(date +%s)"
    echo '已移除本工具安装的三个库，保留安装记录。'; exit 0 ;;
  apply) ;;
  *) exit 2 ;;
esac
errors=$(missing)
[[ -n $errors ]] || { echo '没有缺库，不需修复'; exit 0; }
[[ $errors = libxml2.so.2 && -w . ]] || { echo "仅处理个人目录下缺少 libxml2.so.2 的情况。当前缺少 $errors"; exit 1; }
command -v patchelf >/dev/null || { echo '请安装 patchelf'; exit 1; }
for file in "${libs[@]}" "$record"; do
    [[ ! -e $file && ! -L $file ]] || { echo "已有文件 $file，停止以避免覆盖"; exit 1; }
done
image=${SIMULATION_IMAGE:-diff-exec-simulation:developer-v1.1-sim12}
tmp=$(mktemp -d "$dir/.compat-XXXXXXXX")
cid=''
cleanup() {
    local status=$?
    if [[ -n $cid ]]; then docker rm "$cid" >/dev/null || status=$?; fi
    rm -rf -- "$tmp"
    exit "$status"
}
trap cleanup EXIT
mkdir "$tmp/record"
docker image inspect "$image" --format '{{.Id}}' > "$tmp/record/image-id"
cid=$(docker create --pull=never --network none "$image")
for file in "${libs[@]}"; do
    docker cp -L "$cid:/usr/lib/x86_64-linux-gnu/$file" "$tmp/$file"
done
for pkg in libxml2 libicu66; do
    docker cp -L "$cid:/usr/share/doc/$pkg/copyright" "$tmp/record/$pkg.copyright"
done
for file in libxml2.so.2 libicuuc.so.66; do patchelf --set-rpath '$ORIGIN' "$tmp/$file"; done
(cd "$tmp"; sha256sum "${libs[@]}" > record/SHA256SUMS)
for file in "${libs[@]}"; do ln "$tmp/$file" "$file"; done
mv -T "$tmp/record" "$record"
errors=$(missing)
[[ -z $errors ]] || { echo "仍有依赖缺失 $errors，请使用 undo 移除本次安装"; exit 1; }
"$editor" -version

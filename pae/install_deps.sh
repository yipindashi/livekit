#!/usr/bin/env bash
# 安装 python-agents-examples 的 Python 依赖。
# 目的：单条依赖安装失败（例如 annoy 只有源码包、需要 g++ 编译）不能导致其余依赖全部缺失。
# 失败条目写入 /app/repo/pae/install-failures.txt，脚本本身在基础依赖装好后总是成功退出。
set -u

REQ_FILE="${1:-/app/repo/requirements.txt}"
REPORT="/app/repo/pae/install-failures.txt"
: > "$REPORT"

echo "=== 基础依赖（控制台自身需要）"
if ! pip install pyyaml python-dotenv requests; then
  echo "ERROR: 基础依赖安装失败"
  exit 1
fi

echo "=== 预装 CPU 版 torch（避免 torch 默认依赖拉取整套 CUDA / nvidia 包，镜像会从约 13GB 缩到约 2GB）"
TORCH_INSTALLED=0
for idx in "https://download.pytorch.org/whl/cpu" "https://mirror.sjtu.edu.cn/pytorch-wheels/cpu"; do
  if pip install --index-url "$idx" --extra-index-url https://pypi.tuna.tsinghua.edu.cn/simple "torch==2.9.1+cpu"; then
    TORCH_INSTALLED=1
    echo "=== CPU 版 torch 已安装（index: $idx）"
    break
  fi
  echo "WARN: 从 $idx 安装 CPU 版 torch 失败，尝试下一个源"
done
if [ "$TORCH_INSTALLED" != "1" ]; then
  echo "WARN: CPU 版 torch 安装失败，requirements 中的 moondream/kestrel 会尝试安装默认 torch（可能拉取 CUDA 依赖）"
fi

TOOLS_INSTALLED=0
if ! command -v g++ >/dev/null 2>&1; then
  echo "=== 尝试安装编译工具（annoy 等源码包需要 g++）"
  if apt-get update && apt-get install -y --no-install-recommends build-essential; then
    TOOLS_INSTALLED=1
    echo "=== build-essential 已安装"
  else
    echo "WARN: apt 安装 build-essential 失败，需要编译器的包会安装失败"
  fi
fi

echo "=== 逐条安装 $REQ_FILE"
while IFS= read -r line || [ -n "$line" ]; do
  req="$(printf '%s\n' "$line" | sed -e 's/#.*//' -e 's/\r$//' -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')"
  if [ -z "$req" ]; then
    continue
  fi
  echo "--- pip install: $req"
  if ! pip install "$req"; then
    echo "WARN: pip install 失败: $req"
    printf '%s\n' "$req" >> "$REPORT"
  fi
done < "$REQ_FILE"

echo "=== 安装火山方舟语音插件 livekit-plugins-volcengine（提供 volcengine.STT/TTS/LLM）"
if ! pip install "livekit-plugins-volcengine==1.9.5.post1"; then
  echo "WARN: pip install 失败: livekit-plugins-volcengine==1.9.5.post1"
  printf '%s\n' "livekit-plugins-volcengine==1.9.5.post1" >> "$REPORT"
fi

if [ "$TOOLS_INSTALLED" = "1" ]; then
  echo "=== 卸载 build-essential 以减小镜像体积"
  apt-get purge -y --auto-remove build-essential >/dev/null 2>&1 || true
fi
rm -rf /var/lib/apt/lists /root/.cache/pip

echo "=== 安装失败的条目（如有）："
if [ -s "$REPORT" ]; then
  cat "$REPORT"
else
  echo "(none)"
fi

echo "=== 校验关键模块可导入"
python3 - <<'PY'
import importlib
for mod in ("yaml", "dotenv", "json", "http.server", "livekit.agents", "livekit.plugins.volcengine", "torch"):
    try:
        importlib.import_module(mod)
        print("ok:", mod)
    except Exception as exc:
        print("MISSING:", mod, exc)
PY

# LiveKit Agents 示例统一镜像（上游 livekit-examples/python-agents-examples）
# 基础镜像使用 Harbor 中转的 python:3.11-slim（10.20.30.1:30003/library/python:3.11-slim），
# 避免 self-hosted runner 直连 Docker Hub 超时；pip 走国内镜像源。
# 镜像内容：上游全部示例源码（/app/repo）+ 常驻控制台（/app/repo/pae/console.py，端口 8080）。
FROM 10.20.30.1:30003/library/python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple \
    PIP_DEFAULT_TIMEOUT=120 \
    PAE_REPO=/app/repo \
    PAE_PORT=8080

WORKDIR /app

# 构建上下文 .pae-src 是上游仓库在固定 commit 上的源码（含 pae/ 控制台文件，不含 .git）
COPY . /app/repo

# 依赖安装失败不阻断镜像构建（大量示例依赖第三方插件，部分包在镜像源/架构上可能不可用），
# 但记录日志以便排查；pyyaml 用于解析 docs/index.yaml 示例索引。
RUN pip install --no-cache-dir pyyaml \
 && (pip install --no-cache-dir -r /app/repo/requirements.txt \
     || echo "WARN: some python-agents-examples dependencies failed to install") \
 && python3 -c "import yaml, json, http.server"

EXPOSE 8080
CMD ["python3", "-u", "/app/repo/pae/console.py"]

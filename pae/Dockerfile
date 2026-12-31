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

# 所有示例的对话 LLM 统一换成 DeepSeek（deepseek-flash）：
# openai.LLM / openai.LLM.with_xxx / inference.LLM / google.LLM / ChatOpenAI
#   -> openai.LLM.with_deepseek(model="deepseek-flash")（ChatOpenAI 走 DeepSeek 的 OpenAI 兼容端点）
# DeepSeek key 由环境变量 DEEPSEEK_API_KEY 提供（Secret livekit-pae-keys，可选注入）。
RUN python3 /app/repo/pae/patch_deepseek.py /app/repo

# 依赖安装：pae/install_deps.sh 逐条安装 requirements.txt，单条失败只记录不中断。
# 旧写法一次性 `pip install -r` 在 annoy（只有源码包，需要 g++）编译失败时整条退出，
# 导致 python-dotenv 等所有依赖都没装上。
RUN chmod +x /app/repo/pae/install_deps.sh && bash /app/repo/pae/install_deps.sh /app/repo/requirements.txt

EXPOSE 8080
CMD ["python3", "-u", "/app/repo/pae/console.py"]

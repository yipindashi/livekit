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

# 所有示例的 LLM / STT / TTS 统一换成火山方舟（livekit-plugins-volcengine）：
#   openai.LLM / openai.LLM.with_xxx / inference.LLM / google.LLM / ChatOpenAI
#       -> volcengine.LLM(model=os.environ.get("VOLCENGINE_LLM_MODEL", "doubao-seed-2-0-lite-260428"))
#   deepgram.STT / inference.STT / gladia.STT / speechmatics.STT -> volcengine.STT()
#   cartesia.TTS / elevenlabs.TTS / inworld.TTS / openai.TTS / rime.TTS / playai.TTS / inference.TTS -> volcengine.TTS()
# 实时语音模型（端到端）：
#   openai.realtime.RealtimeModel / aws.realtime.RealtimeModel -> volcengine.SeedDuplex()   （豆包端到端实时语音 3.0）
#   google.beta.realtime.RealtimeModel                         -> volcengine.SeedRealtime()  （豆包端到端实时音视频 1.0，含视频输入）
# 凭据经环境变量提供：VOLCENGINE_LLM_API_KEY、
#   VOLCENGINE_STT_API_KEY（新版控制台 API Key；缺失时回退 VOLCENGINE_STT_APP_ID + VOLCENGINE_STT_ACCESS_TOKEN 旧版鉴权）、
#   VOLCENGINE_TTS_API_KEY、VOLCENGINE_REALTIME_API_KEY（SeedDuplex / SeedRealtime）
RUN python3 /app/repo/pae/patch_volcengine.py /app/repo

# 依赖安装：pae/install_deps.sh 逐条安装 requirements.txt，单条失败只记录不中断。
# 旧写法一次性 `pip install -r` 在 annoy（只有源码包，需要 g++）编译失败时整条退出，
# 导致 python-dotenv 等所有依赖都没装上。
RUN chmod +x /app/repo/pae/install_deps.sh && bash /app/repo/pae/install_deps.sh /app/repo/requirements.txt

# 给 livekit-plugins-volcengine 的 STT 补上新版控制台 API Key 鉴权（X-Api-Key）；
# 插件 1.9.5.post1 只发旧版 X-Api-App-Key / X-Api-Access-Key，新版控制台 API Key 会 401。
RUN python3 /app/repo/pae/patch_volcengine_stt.py

EXPOSE 8080
CMD ["python3", "-u", "/app/repo/pae/console.py"]

# LiveKit Meet（官方前端 livekit-examples/meet）镜像
# 基础镜像使用 Harbor 内的 node:22-alpine 转存副本（10.20.30.1:30003/library/node:22-alpine），
# 避免 self-hosted runner 直接从 Docker Hub 拉取超时。
# npm 依赖走国内镜像源 registry.npmmirror.com：runner 直连 registry.npmjs.org 只有 ~15 KB/s，
# 438 个包下载超过 45 分钟被超时取消。
# 上游源码不在此镜像内拉取：构建工作流在 runner 主机上按固定 commit 拉取源码，
# 再以 .meet-src 目录作为构建上下文（COPY . /src）。
FROM 10.20.30.1:30003/library/node:22-alpine AS build
ENV NEXT_TELEMETRY_DISABLED=1 \
    NPM_CONFIG_REGISTRY=https://registry.npmmirror.com
COPY . /src
WORKDIR /src
RUN npm install -g pnpm@10.18.2 \
 && pnpm config set registry https://registry.npmmirror.com \
 && pnpm install --frozen-lockfile \
 && pnpm build

FROM 10.20.30.1:30003/library/node:22-alpine AS run
ENV NODE_ENV=production \
    PORT=3000 \
    NEXT_TELEMETRY_DISABLED=1 \
    NPM_CONFIG_REGISTRY=https://registry.npmmirror.com
RUN npm install -g pnpm@10.18.2
WORKDIR /app
COPY --from=build /src /app
EXPOSE 3000
CMD ["pnpm", "start"]

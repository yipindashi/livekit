# LiveKit Meet（官方前端 livekit-examples/meet）镜像
# 上游源码不在此镜像内拉取：构建工作流在 runner 主机上按固定 commit 拉取源码，
# 再以 .meet-src 目录作为构建上下文（COPY . /src），避免构建容器内 git 访问 GitHub 不稳定
FROM node:22-alpine AS build
ENV NEXT_TELEMETRY_DISABLED=1
COPY . /src
WORKDIR /src
RUN npm install -g pnpm@10.18.2 \
 && pnpm install --frozen-lockfile \
 && pnpm build

FROM node:22-alpine AS run
ENV NODE_ENV=production \
    PORT=3000 \
    NEXT_TELEMETRY_DISABLED=1
RUN npm install -g pnpm@10.18.2
WORKDIR /app
COPY --from=build /src /app
EXPOSE 3000
CMD ["pnpm", "start"]

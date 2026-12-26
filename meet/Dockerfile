# LiveKit Meet（官方前端 livekit-examples/meet）镜像
# 构建时按固定 commit 从上游拉取源码，避免把整个 Next.js 前端复制进本仓库
FROM node:22-alpine AS build
ARG MEET_REPO=https://github.com/livekit-examples/meet.git
ARG MEET_COMMIT=489508e43b4a8fb6bce1137b48cd029e20d940b8
ENV NEXT_TELEMETRY_DISABLED=1
RUN apk add --no-cache git ca-certificates
RUN git clone --filter=blob:none --no-checkout "$MEET_REPO" /src \
 && git -C /src checkout "$MEET_COMMIT"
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

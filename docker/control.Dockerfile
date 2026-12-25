# syntax=docker/dockerfile:1
# 控制面镜像（G0-1 骨架；真实构建与验证在 S1–S3 / G0-6 与 MS6 打包时收口）
# 形态：Python 3.12 + 预构建的 web/dist 静态资源；无 Chromium（Chromium 只在 runner 镜像）

FROM node:22-slim AS web-build
WORKDIR /src/web
RUN corepack enable
COPY web/package.json web/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY web/ ./
RUN pnpm build

FROM python:3.12-slim AS runtime
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy
COPY --from=ghcr.io/astral-sh/uv:0.11.31 /uv /uvx /bin/

RUN useradd --create-home --uid 10001 traceproof
WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/ ./
RUN uv sync --frozen --no-dev
COPY --from=web-build /src/web/dist /app/web/dist

ENV TRACEPROOF_HOST=0.0.0.0 \
    TRACEPROOF_PORT=8765
USER traceproof
EXPOSE 8765
CMD ["uv", "run", "--no-sync", "python", "-m", "traceproof", "start"]

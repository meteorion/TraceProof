# syntax=docker/dockerfile:1
# Runner 镜像（G0-1 骨架；真实依赖在 G0-6 S1 / G3-5 / G5-2 精确锁定后补齐）
# 目标形态（ADR-23）：Python 3.12 + Chromium + Playwright Python + browser-use（精确 patch），
# 无控制面依赖、非 root、只读根 + tmpfs 工作区、无宿主挂载、无 docker socket、出网走白名单代理。

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
COPY --from=ghcr.io/astral-sh/uv:0.11.31 /uv /uvx /bin/

RUN useradd --create-home --uid 10002 runner
WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock ./
# TODO(G0-6 S1): 追加精确版本 browser-use / playwright，安装 Chromium 并固化镜像 digest
CMD ["python", "-c", "print('traceproof runner image skeleton (G0-1); runner entry lands in G2-1')"]

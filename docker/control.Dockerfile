# syntax=docker/dockerfile:1
# TraceProof 控制面镜像（G6-3 / T6-2）
# 形态：多阶段构建——Node 22 只用于构建 web/dist，运行期是 Python 3.12 + uv 同步出的
# 后端虚拟环境。不包含 Chromium / Playwright / browser-use / runner 依赖；浏览器任务的
# Runner 仍在 docker/runner.Dockerfile 镜像里按任务容器执行。
#
# 构建（仓库根目录）：
#   docker build -f docker/control.Dockerfile -t traceproof-control:local .
# 运行（挂载数据卷）：
#   docker run --rm -p 127.0.0.1:8765:8765 -v traceproof-data:/var/lib/traceproof \
#     traceproof-control:local
# 或 compose：
#   docker compose -f docker/compose.yaml up --build
#
# 数据/密钥约定：
#   /var/lib/traceproof/{traceproof.db,evidence/,cases-repo/} 为持久卷。
#   模型密钥不写入镜像/配置；运行时通过环境变量注入（变量名由 config.toml 的
#   [model].api_key_env 决定，当前默认 AI_DASHSCOPE_API_KEY）。容器内 keyring
#   不可用时只用环境变量。

FROM node:22-slim AS web-build
WORKDIR /src/web
RUN corepack enable
COPY web/package.json web/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY web/ ./
RUN pnpm build

FROM python:3.12-slim AS runtime
ARG UV_VERSION=0.11.31
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

# git 用于本地 cases-repo；ca-certificates 用于访问模型网关/HTTPS。
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates git \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 --shell /usr/sbin/nologin traceproof

COPY --from=ghcr.io/astral-sh/uv:0.11.31 /uv /uvx /bin/

WORKDIR /app/backend
# 先装依赖（只复制锁文件），利用层缓存；项目本身随后以 editable 方式安装。
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# 后端源码、迁移、alembic 配置。
COPY backend/ /app/backend/
RUN uv sync --frozen --no-dev
ENV PATH="/app/backend/.venv/bin:${PATH}"

# 前端产物放在 app.py 约定的仓库根 web/dist，以及示例 SUT、用例和默认配置。
COPY --from=web-build /src/web/dist /app/web/dist
COPY examples/ /app/examples/
COPY config.toml /app/config.toml
COPY scripts/ /app/scripts/

# 非 root 运行，数据卷默认目录与镜像同属 traceproof。
RUN mkdir -p /var/lib/traceproof/evidence /var/lib/traceproof/cases-repo \
    && chown -R traceproof:traceproof /app /var/lib/traceproof

ENV TRACEPROOF_CONFIG=/app/config.toml \
    TRACEPROOF_HOST=0.0.0.0 \
    TRACEPROOF_PORT=8765 \
    TRACEPROOF_STORAGE__DB_PATH=/var/lib/traceproof/traceproof.db \
    TRACEPROOF_EVIDENCE__ROOT=/var/lib/traceproof/evidence \
    TRACEPROOF_CASES_REPO=/var/lib/traceproof/cases-repo

VOLUME ["/var/lib/traceproof"]
USER traceproof
EXPOSE 8765

# 健康检查只依赖 Python 标准库；与 /api/health 的真实响应一致。
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request; r=urllib.request.urlopen('http://127.0.0.1:8765/api/health', timeout=3); raise SystemExit(0 if r.status == 200 else 1)"]

CMD ["python", "-m", "traceproof", "start"]

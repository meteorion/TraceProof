# Runner 镜像（G0-6 S1 锁定；ADR-23 单镜像双入口）
#
# 依赖版本唯一定义在 backend/pyproject.toml 的 `runner` 组 + backend/uv.lock（--frozen）：
#   playwright==1.56.0（驱动 + Chromium build 1194）· browser-use==0.11.1
# 同一镜像双入口：
#   1) Playwright 编译 / 执行：python -m traceproof.spikes.s2_thin_runner --manifest ... --shard 0/1 --out ...
#   2) browser-use 有界探索：  python -m traceproof.spikes.s1_env --base-url ... --out ...
# 约束：只装 runner 组（不含控制面依赖）；模型密钥运行时注入、不进镜像；非 root。
#
# 本地验证（需 Docker 引擎；镜像已在本机构建为 traceproof-runner:local，真实 digest 已回填 docker/runner.digest）：
#   docker build -f docker/runner.Dockerfile -t traceproof-runner:local .
#   docker run --rm --entrypoint python traceproof-runner:local -c "import importlib.metadata as m; print(m.version('browser-use'), m.version('playwright'))"

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONPATH=/app/backend
COPY --from=ghcr.io/astral-sh/uv:0.11.31 /uv /uvx /bin/

RUN useradd --create-home --uid 10002 runner
WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock ./
# 只装 runner 组（playwright + browser-use 及传递依赖），不装 fastapi / typer 等控制面依赖
RUN uv sync --frozen --no-install-project --only-group runner \
 && /app/backend/.venv/bin/playwright install --with-deps chromium \
 && chmod -R a+rX /ms-playwright
COPY backend/traceproof ./traceproof
COPY backend/traceproof_runner ./traceproof_runner
ENV PATH="/app/backend/.venv/bin:${PATH}"

USER runner
CMD ["python", "-c", "import importlib.metadata as m, pathlib; print('traceproof runner:', 'playwright', m.version('playwright'), '| browser-use', m.version('browser-use'), '|', [p.name for p in pathlib.Path('/ms-playwright').glob('chromium*')])"]

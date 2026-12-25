"""`traceproof doctor`：环境自检与可操作修复步骤（G0-2）。

检查项：Python / uv / SQLite / 构建链 / Playwright 浏览器 / Docker / 模型连通。
每项返回 `pass` / `warn` / `fail`；存在 `fail` 时 CLI 退出码为 1。检查逻辑可注入替换（测试用）。
"""

from __future__ import annotations

import importlib.util
import os
import platform
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from traceproof import __version__
from traceproof.config import AppConfig

Status = Literal["pass", "warn", "fail"]

MIN_SQLITE = (3, 35, 0)
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


@dataclass(frozen=True)
class CheckResult:
    name: str
    status: Status
    summary: str
    fix: str | None = None

    def to_dict(self) -> dict[str, str]:
        data = {"name": self.name, "status": self.status, "summary": self.summary}
        if self.fix:
            data["fix"] = self.fix
        return data


Probe = Callable[[AppConfig, float], CheckResult]


@dataclass(frozen=True)
class DoctorReport:
    checks: tuple[CheckResult, ...]
    version: str = __version__

    def counts(self) -> dict[str, int]:
        counts = {"pass": 0, "warn": 0, "fail": 0}
        for check in self.checks:
            counts[check.status] += 1
        return counts

    @property
    def ok(self) -> bool:
        """无 fail 即成功（warn 会展示但退出码为 0）。"""
        return all(check.status != "fail" for check in self.checks)

    @property
    def all_green(self) -> bool:
        return all(check.status == "pass" for check in self.checks)

    def to_dict(self) -> dict[str, object]:
        return {
            "version": self.version,
            "ok": self.ok,
            "all_green": self.all_green,
            "summary": self.counts(),
            "checks": [check.to_dict() for check in self.checks],
        }


def run_doctor(
    config: AppConfig,
    *,
    timeout: float = 5.0,
    checks: Sequence[Probe] | None = None,
) -> DoctorReport:
    """顺序执行检查；单个检查抛异常时记为 fail，不影响其余检查。"""
    probes = list(checks) if checks is not None else default_checks()
    results: list[CheckResult] = []
    for probe in probes:
        try:
            results.append(probe(config, timeout))
        except Exception as exc:  # noqa: BLE001 - 自检必须给出结果而不是崩溃
            name = getattr(probe, "__name__", "check").removeprefix("check_")
            results.append(
                CheckResult(
                    name=name,
                    status="fail",
                    summary=f"检查异常：{type(exc).__name__}: {exc}",
                    fix="这是 doctor 自身的异常，请把该输出反馈给维护者",
                )
            )
    return DoctorReport(checks=tuple(results))


# ---------- 具体检查 ----------


def check_python(config: AppConfig, timeout: float) -> CheckResult:
    version = platform.python_version()
    if sys.version_info[:2] == (3, 12):
        return CheckResult("python", "pass", f"Python {version}（3.12 基线）")
    return CheckResult(
        "python",
        "fail",
        f"Python {version} 不符合 3.12 基线",
        fix="执行 `uv python install 3.12`，并从仓库根用 `uv run --directory backend ...` 或 `make` 启动",
    )


def check_uv(config: AppConfig, timeout: float) -> CheckResult:
    exe = shutil.which("uv")
    if not exe:
        return CheckResult(
            "uv",
            "fail",
            "未找到 uv",
            fix=(
                "安装 uv（https://docs.astral.sh/uv/ ：Windows `powershell -c "
                '"irm https://astral.sh/uv/install.ps1 | iex"`），重开终端后重试'
            ),
        )
    try:
        done = subprocess.run(
            [exe, "--version"], capture_output=True, text=True, timeout=max(timeout, 2), check=False
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return CheckResult("uv", "fail", f"uv 无法执行：{exc}", fix="重新安装 uv 并确认 PATH 中有 uv")
    if done.returncode != 0:
        return CheckResult("uv", "fail", "uv 版本查询失败", fix="重新安装 uv")
    return CheckResult("uv", "pass", done.stdout.strip() or "uv 可用")


def check_sqlite(config: AppConfig, timeout: float) -> CheckResult:
    version_text = sqlite3.sqlite_version
    version_tuple = tuple(int(p) for p in version_text.split(".")[:3])
    if version_tuple < MIN_SQLITE:
        return CheckResult(
            "sqlite",
            "fail",
            f"SQLite {version_text} 低于最低要求 {'.'.join(map(str, MIN_SQLITE))}",
            fix="升级 Python / uv（`uv python install 3.12 --reinstall`）以获取内置较新 SQLite",
        )
    fd, tmp_name = tempfile.mkstemp(prefix="traceproof-doctor-", suffix=".db")
    os.close(fd)
    try:
        with sqlite3.connect(tmp_name) as conn:
            mode = conn.execute("PRAGMA journal_mode=WAL").fetchone()
        if not mode or str(mode[0]).lower() != "wal":
            return CheckResult(
                "sqlite",
                "fail",
                f"SQLite {version_text} 无法开启 WAL 模式",
                fix="检查数据库文件是否位于只读/网络盘",
            )
    finally:
        for suffix in ("", "-wal", "-shm"):
            try:
                Path(tmp_name + suffix).unlink()
            except OSError:
                pass
    return CheckResult("sqlite", "pass", f"SQLite {version_text}（≥ 3.35，WAL 可用）")


def check_build_chain(config: AppConfig, timeout: float) -> CheckResult:
    node = shutil.which("node")
    pnpm = shutil.which("pnpm")
    if not node or not pnpm:
        missing = ", ".join(name for name, okay in (("node", node), ("pnpm", pnpm)) if not okay)
        return CheckResult(
            "build_chain",
            "fail",
            f"构建链缺少：{missing}",
            fix=(
                "安装 Node 22（含 corepack）后执行 `corepack enable`，或 `npm i -g pnpm@9`；"
                "Node 仅在构建期需要（ADR-18）"
            ),
        )
    node_ver = _cmd_version(node, timeout)
    pnpm_ver = _cmd_version(pnpm, timeout)
    dist_index = Path(__file__).resolve().parents[2] / "web" / "dist" / "index.html"
    if not dist_index.is_file():
        return CheckResult(
            "build_chain",
            "warn",
            f"{node_ver} / pnpm {pnpm_ver} 可用，但 web/dist 尚未构建",
            fix="执行 `pnpm --dir web build`（构建产物由控制进程托管）；开发调试可直接用 `make dev`",
        )
    return CheckResult("build_chain", "pass", f"{node_ver} / pnpm {pnpm_ver}，web/dist 已构建")


def _playwright_browser_dirs() -> list[Path]:
    configured = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if configured and configured != "0":
        return [Path(configured)]
    home = Path.home()
    if os.name == "nt":
        local_app_data = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
        return [local_app_data / "ms-playwright"]
    if sys.platform == "darwin":
        return [home / "Library" / "Caches" / "ms-playwright"]
    return [home / ".cache" / "ms-playwright"]


def check_playwright(config: AppConfig, timeout: float) -> CheckResult:
    has_package = importlib.util.find_spec("playwright") is not None
    chromium_dirs: list[Path] = []
    for base in _playwright_browser_dirs():
        if base.is_dir():
            chromium_dirs.extend(p for p in base.iterdir() if p.is_dir() and "chromium" in p.name.lower())
    if has_package and chromium_dirs:
        return CheckResult(
            "playwright",
            "pass",
            f"Playwright Python 与 Chromium 已就绪（{len(chromium_dirs)} 个 Chromium 目录）",
        )
    if has_package and not chromium_dirs:
        return CheckResult(
            "playwright",
            "fail",
            "已安装 playwright 包，但未找到 Chromium 浏览器",
            fix="执行 `uv run --directory backend playwright install chromium`（S1 起还会锁精确版本）",
        )
    return CheckResult(
        "playwright",
        "fail",
        "未安装 Playwright Python / Chromium" + ("（已有 Chromium，缺包）" if chromium_dirs else ""),
        fix=(
            "G0-6 S1 锁定版本后：`uv add --directory backend playwright==<精确版本>` 并 "
            "`uv run --directory backend playwright install chromium`"
        ),
    )


def check_docker(config: AppConfig, timeout: float) -> CheckResult:
    exe = shutil.which("docker")
    if not exe:
        return CheckResult(
            "docker",
            "fail",
            "未找到 docker CLI",
            fix=(
                "安装 Docker Desktop / Docker Engine；未装 Docker 时只允许 demo SUT 本地运行，"
                "真实环境执行保持关闭（runner.allow_real_env=false）"
            ),
        )
    try:
        done = subprocess.run(
            [exe, "version", "--format", "{{.Server.Version}}"],
            capture_output=True,
            text=True,
            timeout=max(timeout, 2),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return CheckResult(
            "docker",
            "fail",
            f"docker CLI 存在但无法执行：{exc}",
            fix=(
                "确认 Docker Desktop / Docker Engine 已启动且当前用户有权限；"
                "否则保持 runner.allow_real_env=false，仅跑 demo SUT"
            ),
        )
    if done.returncode != 0 or not done.stdout.strip():
        reason = (done.stderr or done.stdout or "").strip().splitlines()
        reason_text = reason[-1] if reason else "Engine 未响应"
        return CheckResult(
            "docker",
            "fail",
            f"Docker Engine 不可达（{reason_text}）",
            fix=(
                "启动 Docker Desktop（或 `sudo systemctl start docker`）；"
                "未装 Docker 时只允许 demo SUT 本地运行"
            ),
        )
    return CheckResult("docker", "pass", f"Docker Engine {done.stdout.strip()} 可用")


def check_model(config: AppConfig, timeout: float) -> CheckResult:
    model_cfg = config.model
    if not model_cfg.base_url or not model_cfg.model:
        return CheckResult(
            "model",
            "fail",
            "模型未配置（model.base_url / model.model 为空）",
            fix=(
                "在 config.toml 的 [model] 填写 base_url（OpenAI 兼容地址，如 https://api.example.com/v1）"
                "与 model，并设置环境变量 TRACEPROOF_MODEL_API_KEY；不要把密钥写进 config.toml"
            ),
        )
    parsed = urllib.parse.urlparse(model_cfg.base_url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return CheckResult(
            "model",
            "fail",
            f"model.base_url 不是合法的 http(s) 地址：{model_cfg.base_url}",
            fix="把 [model] base_url 改为 OpenAI 兼容端点（例如 http://127.0.0.1:11434/v1 或 https://api.example.com/v1）",
        )
    api_key = os.environ.get(model_cfg.api_key_env, "")
    if parsed.hostname not in _LOCAL_HOSTS and not api_key:
        return CheckResult(
            "model",
            "fail",
            f"缺少模型 API Key（环境变量 {model_cfg.api_key_env} 未设置）",
            fix=f"设置环境变量 {model_cfg.api_key_env}（勿写入 config.toml）；G3-2 起改用 OS keychain 保存",
        )
    url = model_cfg.base_url.rstrip("/") + "/models"
    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - 用户显式配置的端点
            status = response.status
    except urllib.error.HTTPError as exc:
        return CheckResult(
            "model",
            "fail",
            f"模型端点返回 HTTP {exc.code}（{url}）",
            fix=(
                "检查 base_url / model 名称 / API Key 是否有效；"
                "确认提供方是 OpenAI 兼容接口（需支持 GET /models）"
            ),
        )
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        return CheckResult(
            "model",
            "fail",
            f"模型端点不可达（{url}）：{reason}",
            fix="检查网络 / 代理 / base_url；本地模型先启动推理服务；或暂时保留此红项并在 MS3 前配置",
        )
    if status != 200:
        return CheckResult(
            "model",
            "fail",
            f"模型端点返回 HTTP {status}（{url}）",
            fix="检查 base_url 是否为 OpenAI 兼容前缀（通常以 /v1 结尾）",
        )
    return CheckResult("model", "pass", f"{model_cfg.model} @ {model_cfg.base_url} 可达")


def _cmd_version(exe: str, timeout: float) -> str:
    try:
        done = subprocess.run(
            [exe, "--version"], capture_output=True, text=True, timeout=max(timeout, 2), check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return f"{Path(exe).name} ?"
    return (
        (done.stdout or done.stderr).strip().splitlines()[0]
        if (done.stdout or done.stderr).strip()
        else Path(exe).name
    )


def default_checks() -> list[Probe]:
    return [
        check_python,
        check_uv,
        check_sqlite,
        check_build_chain,
        check_playwright,
        check_docker,
        check_model,
    ]

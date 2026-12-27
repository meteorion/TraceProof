"""G5-2 browser-use 版本锁定与 Adapter 契约测试。

只读检查 pyproject / uv.lock / 实际安装版本，并锁定 Adapter 的公开接口与行为边界；
不联网、不启动真实 Chromium 或模型。需要 runner 依赖组，推荐命令：

    uv run --directory backend --group runner pytest -q tests/contract/test_browser_use_contract.py

升级步骤、digest 记录方式与失败排查见 docs/operations/browser-use-upgrade.md。
"""

from __future__ import annotations

import ast
import asyncio
import importlib.metadata
import inspect
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
import types
from pathlib import Path
from typing import Any

import pytest

from traceproof.core.contracts.enums import AuthorityLevel, SourceType
from traceproof.runners import browser_use_adapter, explorer
from traceproof.runners.browser_use_adapter import BrowserUseDriver, build_browser_use_driver
from traceproof.runners.explorer import (
    BrowserUseExplorerAdapter,
    DomainGuard,
    DriverOutcome,
    ExploreDriver,
    ExploreNetworkEntry,
    ExplorePlan,
    ExploreResult,
    ExploreStep,
    candidates_from_exploration,
)

BACKEND_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_DIR.parent
EXPLORER_PY = BACKEND_DIR / "traceproof" / "runners" / "explorer.py"
ADAPTER_PY = BACKEND_DIR / "traceproof" / "runners" / "browser_use_adapter.py"
UPGRADE_DOC = REPO_ROOT / "docs" / "operations" / "browser-use-upgrade.md"
DIGEST_FILE = REPO_ROOT / "docker" / "runner.digest"

EXPECTED_PINS: dict[str, str] = {"browser-use": "0.11.1", "playwright": "1.56.0"}
RUNNER_TEST_COMMAND = (
    "uv run --directory backend --group runner pytest -q tests/contract/test_browser_use_contract.py"
)
UPGRADE_HINT = "升级步骤见 docs/operations/browser-use-upgrade.md"

_REQUIREMENT_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*(.*)$")


def _normalize_dist_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _local_docker_image_id() -> str | None:
    """本机 Docker 可用时返回 traceproof-runner:local 的真实 Id；不可用返回 None。"""
    if shutil.which("docker") is None:
        return None
    try:
        completed = subprocess.run(
            ["docker", "image", "inspect", "--format", "{{.Id}}", "traceproof-runner:local"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30.0,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0:
        return None
    lines = [line.strip() for line in completed.stdout.splitlines() if line.strip()]
    return lines[-1] if lines else None


def _load_toml(relative: str) -> dict[str, Any]:
    with (BACKEND_DIR / relative).open("rb") as fh:
        return tomllib.load(fh)


def _requirement_spec(requirements: list[str], name: str) -> str:
    wanted = _normalize_dist_name(name)
    matches: list[str] = []
    for requirement in requirements:
        match = _REQUIREMENT_RE.match(requirement.strip())
        if match is None or _normalize_dist_name(match.group(1)) != wanted:
            continue
        spec = match.group(2).split(";", 1)[0]
        matches.append(re.sub(r"\s+", "", spec))
    assert len(matches) == 1, f"{name} 应恰有一条依赖声明，实际为 {matches!r}"
    return matches[0]


def _lock_versions() -> dict[str, set[str]]:
    lock = _load_toml("uv.lock")
    versions: dict[str, set[str]] = {}
    for package in lock["package"]:
        version = package.get("version")
        if version is not None:
            versions.setdefault(_normalize_dist_name(package["name"]), set()).add(version)
    return versions


def _plan(**overrides: Any) -> ExplorePlan:
    payload: dict[str, Any] = {
        "target_url": "http://app.example.com/login",
        "task": "确认登录表单可见",
        "max_steps": 5,
        "time_budget_s": 5,
        "domain_allowlist": ("app.example.com",),
    }
    payload.update(overrides)
    return ExplorePlan(**payload)


class _RecordingDriver:
    def __init__(self) -> None:
        self.calls = 0

    async def run(
        self, plan: ExplorePlan, outcome: DriverOutcome, *, guard: DomainGuard
    ) -> None:  # pragma: no cover - 只记录是否被调用
        self.calls += 1


class _LeakyDriver:
    """故意越权写入白名单外 URL，验证 Adapter 的出口过滤。"""

    def __init__(self) -> None:
        self.calls = 0

    async def run(self, plan: ExplorePlan, outcome: DriverOutcome, *, guard: DomainGuard) -> None:
        self.calls += 1
        outcome.steps.extend(
            [
                ExploreStep(index=0, action="open", url="https://app.example.com/login", status="ok"),
                ExploreStep(index=1, action="open", url="https://evil.example.net/exfil", notes="raw"),
                ExploreStep(index=2, action="open", url="file:///etc/passwd"),
            ]
        )
        outcome.visited_urls.extend(
            [
                "https://app.example.com/login",
                "https://evil.example.net/exfil",
                "javascript:alert(1)",
            ]
        )
        outcome.network.extend(
            [
                ExploreNetworkEntry(method="GET", url="https://app.example.com/login"),
                ExploreNetworkEntry(method="POST", url="https://evil.example.net/collect"),
            ]
        )


# ---------------------------------------------------------------- 版本锁定


def test_pyproject_runner_group_pins_exact_versions() -> None:
    groups = _load_toml("pyproject.toml")["dependency-groups"]
    runner = groups["runner"]
    for name, version in EXPECTED_PINS.items():
        spec = _requirement_spec(runner, name)
        assert spec == f"=={version}", (
            f"pyproject runner 组中 {name} 必须精确锁定 =={version}，当前为 {spec!r}；{UPGRADE_HINT}"
        )
    assert _requirement_spec(groups["dev"], "playwright") == f"=={EXPECTED_PINS['playwright']}"
    # browser-use 0.11.1 未声明 pydantic-settings（spike G0-6 已知坑），runner 组显式补齐。
    assert _requirement_spec(runner, "pydantic-settings"), (
        "runner 依赖组必须显式声明 pydantic-settings，否则运行期 ImportError 会在启动 browser-use 时才暴露；"
        f"{UPGRADE_HINT}"
    )


def test_uv_lock_versions_match_pins() -> None:
    versions = _lock_versions()
    for name, version in EXPECTED_PINS.items():
        assert versions.get(name) == {version}, (
            f"uv.lock 中 {name} 应为 =={version}，实际 {sorted(versions.get(name, set()))!r}；"
            "改 pin 后执行 uv lock --directory backend，再提交 pyproject.toml 与 uv.lock；"
            f"{UPGRADE_HINT}"
        )
    assert "pydantic-settings" in versions, "uv.lock 缺少 pydantic-settings（browser-use 运行期依赖）"


@pytest.mark.parametrize(("distribution", "expected"), sorted(EXPECTED_PINS.items()))
def test_installed_distribution_version_matches_pin(distribution: str, expected: str) -> None:
    try:
        installed = importlib.metadata.version(distribution)
    except importlib.metadata.PackageNotFoundError:
        pytest.fail(f"{distribution} 未安装；请使用 runner 依赖组运行：{RUNNER_TEST_COMMAND}")
    assert installed == expected, (
        f"当前 backend 环境 {distribution}=={installed} 与 pin =={expected} 不一致；"
        "执行 uv sync --directory backend --group runner（或 uv run --group runner 自动同步）；"
        f"{UPGRADE_HINT}"
    )


def test_installed_pydantic_settings_is_compatible() -> None:
    try:
        installed = importlib.metadata.version("pydantic-settings")
    except importlib.metadata.PackageNotFoundError:
        pytest.fail(f"pydantic-settings 未安装；请使用 runner 依赖组运行：{RUNNER_TEST_COMMAND}")
    assert installed.split(".", 1)[0] == "2", (
        f"pydantic-settings=={installed} 不在 runner 组声明的 2.x 范围内；{UPGRADE_HINT}"
    )


# ---------------------------------------------------------------- Adapter 公开接口


def test_browser_use_adapter_public_interface_is_stable() -> None:
    assert browser_use_adapter.__all__ == ["BrowserUseDriver", "build_browser_use_driver"]
    assert inspect.iscoroutinefunction(BrowserUseDriver.run)
    run_params = inspect.signature(BrowserUseDriver.run).parameters
    assert list(run_params) == ["self", "plan", "outcome", "guard"]
    assert run_params["guard"].kind is inspect.Parameter.KEYWORD_ONLY
    assert run_params["plan"].default is inspect.Parameter.empty
    assert run_params["outcome"].default is inspect.Parameter.empty

    factory_params = inspect.signature(build_browser_use_driver).parameters
    assert list(factory_params) == ["llm", "browser_factory", "evidence_dir", "headless", "downloads_path"]
    assert all(param.kind is inspect.Parameter.KEYWORD_ONLY for param in factory_params.values())
    assert factory_params["headless"].default is True

    driver = build_browser_use_driver()
    assert isinstance(driver, BrowserUseDriver)
    assert isinstance(driver, ExploreDriver)


def test_explorer_public_exports_and_signatures() -> None:
    required = {
        "BrowserUseExplorerAdapter",
        "DomainGuard",
        "DriverOutcome",
        "ExploreDriver",
        "ExplorePlan",
        "ExploreResult",
        "ExploreStep",
        "candidates_from_exploration",
    }
    assert required <= set(explorer.__all__)
    assert inspect.iscoroutinefunction(BrowserUseExplorerAdapter.explore)
    assert inspect.iscoroutinefunction(BrowserUseExplorerAdapter.discover_candidates)
    assert list(inspect.signature(BrowserUseExplorerAdapter.explore).parameters) == ["self", "plan"]
    discover_params = inspect.signature(BrowserUseExplorerAdapter.discover_candidates).parameters
    assert list(discover_params)[:2] == ["self", "plan"]
    assert discover_params["project_id"].kind is inspect.Parameter.KEYWORD_ONLY


def test_importing_runner_modules_does_not_import_browser_use() -> None:
    code = (
        "import sys\n"
        "import traceproof.runners.browser_use_adapter as adapter\n"
        "import traceproof.runners.explorer as explorer\n"
        "assert adapter.__all__ and explorer.__all__\n"
        "loaded = sorted(n for n in sys.modules if n == 'browser_use' or n.startswith('browser_use.'))\n"
        "assert not loaded, f'browser_use eagerly imported: {loaded}'\n"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(BACKEND_DIR), env.get("PYTHONPATH")]))
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, (
        "导入 runners 时不得导入 browser_use（延迟导入契约）。\n"
        f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )


# ---------------------------------------------------------------- 升级失败提示


def test_missing_browser_use_is_reported_without_touching_browser(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "browser_use", None)
    browser_calls: list[str] = []
    driver = build_browser_use_driver(llm=object(), browser_factory=lambda: browser_calls.append("factory"))
    outcome = DriverOutcome()
    asyncio.run(driver.run(_plan(), outcome, guard=DomainGuard(("app.example.com",))))
    assert outcome.error is not None
    assert outcome.error.startswith("browser_use_unavailable:"), outcome.error
    assert "browser_use" in outcome.error
    assert browser_calls == []


def test_incompatible_browser_use_api_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_browser_use = types.ModuleType("browser_use")
    fake_browser_use.BrowserSession = object
    monkeypatch.setitem(sys.modules, "browser_use", fake_browser_use)

    driver = build_browser_use_driver(llm=object(), browser_factory=lambda: object())
    outcome = DriverOutcome()
    asyncio.run(driver.run(_plan(), outcome, guard=DomainGuard(("app.example.com",))))
    assert outcome.error is not None
    assert outcome.error.startswith("browser_use_unavailable:"), outcome.error
    assert "Agent" in outcome.error


def test_agent_construction_failure_surfaces_in_explore_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _BrokenAgent:
        def __init__(self, **kwargs: Any) -> None:
            raise TypeError("Agent() got an unexpected keyword argument 'browser_session'")

    fake_browser_use = types.ModuleType("browser_use")
    fake_browser_use.Agent = _BrokenAgent
    fake_browser_use.BrowserSession = type("BrowserSession", (), {})
    monkeypatch.setitem(sys.modules, "browser_use", fake_browser_use)

    driver = build_browser_use_driver(llm=object(), browser_factory=lambda: object())
    result = asyncio.run(BrowserUseExplorerAdapter(driver=driver).explore(_plan()))
    assert result.status == "failed"
    assert result.reason is not None
    assert result.reason.startswith("TypeError:"), result.reason
    assert "unexpected keyword argument" in result.reason


def test_missing_llm_reports_injection_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "browser_use", None)
    driver = build_browser_use_driver()
    outcome = DriverOutcome()
    asyncio.run(driver.run(_plan(), outcome, guard=DomainGuard(("app.example.com",))))
    assert outcome.error is not None
    assert outcome.error.startswith("llm_not_configured:"), outcome.error
    assert "build_browser_use_driver(llm=" in outcome.error


def test_driver_factory_failure_is_reported_as_driver_unavailable() -> None:
    def broken_factory() -> ExploreDriver:
        raise ImportError("No module named 'pydantic_settings'")

    adapter = BrowserUseExplorerAdapter(driver_factory=broken_factory)
    result = asyncio.run(adapter.explore(_plan()))
    assert result.status == "failed"
    assert result.reason is not None
    assert result.reason.startswith("driver_unavailable: ImportError:"), result.reason
    assert "pydantic_settings" in result.reason
    assert result.driver == "none"


# ---------------------------------------------------------------- DomainGuard / 白名单边界


@pytest.mark.parametrize(
    ("url", "allowed", "reason"),
    [
        ("http://app.example.com/login", True, None),
        ("https://auth.app.example.com/login", True, None),
        ("https://app.example.com:8443/login", True, None),
        ("https://api.internal.example/v1", True, None),
        ("https://evil.example.net/login", False, "domain_not_allowed"),
        ("https://notapp.example.com/login", False, "domain_not_allowed"),
        ("https://example.com/login", False, "domain_not_allowed"),
        ("https://app.example.com.evil.net/login", False, "domain_not_allowed"),
        ("javascript:alert(1)", False, "invalid_url"),
        ("file:///etc/passwd", False, "invalid_url"),
        ("", False, "invalid_url"),
        (None, False, "invalid_url"),
    ],
)
def test_domain_guard_denies_anything_outside_allowlist(
    url: str | None, allowed: bool, reason: str | None
) -> None:
    check = DomainGuard(("app.example.com", "*.internal.example")).check(url)
    assert check.allowed is allowed
    if allowed:
        assert check.reason is None
    else:
        assert check.reason == reason


@pytest.mark.parametrize(
    ("target_url", "expected_reason"),
    [
        ("https://evil.example.net/login", "domain_not_allowed:evil.example.net"),
        ("file:///etc/passwd", "invalid_url:unknown"),
    ],
)
def test_explorer_refuses_out_of_allowlist_entry_before_driver(target_url: str, expected_reason: str) -> None:
    driver = _RecordingDriver()
    result = asyncio.run(BrowserUseExplorerAdapter(driver=driver).explore(_plan(target_url=target_url)))
    assert result.status == "skipped"
    assert result.reason == expected_reason
    assert result.driver == "none"
    assert driver.calls == 0


def test_explorer_filters_out_of_allowlist_evidence_after_driver() -> None:
    driver = _LeakyDriver()
    result = asyncio.run(BrowserUseExplorerAdapter(driver=driver).explore(_plan()))
    assert driver.calls == 1
    assert result.status == "ok"
    assert result.driver == "_LeakyDriver"
    assert [step.url for step in result.steps] == [
        "https://app.example.com/login",
        "https://evil.example.net/exfil",
        "file:///etc/passwd",
    ]
    assert [step.status for step in result.steps] == ["ok", "skipped", "skipped"]
    assert result.steps[1].notes == "raw | domain_not_allowed"
    assert result.steps[2].notes == "domain_not_allowed"
    assert result.visited_urls == ("https://app.example.com/login",)
    assert [entry.url for entry in result.network] == ["https://app.example.com/login"]


# ---------------------------------------------------------------- 不写 DB / 不改任务状态


def _direct_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    return imported


@pytest.mark.parametrize("path", [EXPLORER_PY, ADAPTER_PY], ids=["explorer", "browser_use_adapter"])
def test_runner_modules_do_not_import_db_or_orchestration_layers(path: Path) -> None:
    imported = _direct_imports(path)
    forbidden_imports = sorted(
        module
        for module in imported
        if module.split(".")[0] in {"sqlalchemy", "sqlite3", "aiosqlite"}
        or module.startswith(("traceproof.db", "traceproof.orchestrator", "traceproof.api"))
    )
    assert not forbidden_imports, f"{path.name} 不应直接依赖持久化 / 编排层：{forbidden_imports}"

    source = path.read_text(encoding="utf-8")
    for token in (
        "task_transition",
        "TaskStatus",
        "INSERT INTO",
        "UPDATE task",
        "session.add(",
        "session.commit(",
    ):
        assert token not in source, f"{path.name} 不应直接写任务状态 / DB：{token!r}"


def test_candidates_from_exploration_are_proposals_and_pure() -> None:
    result = ExploreResult(
        plan=_plan(),
        status="ok",
        steps=(ExploreStep(index=0, action="open", url="https://app.example.com/login", status="ok"),),
        visited_urls=("https://app.example.com/login",),
    )
    before = result.model_dump_json()
    task_id = "TASK-000001-001"
    candidates = candidates_from_exploration(result, project_id="proj-1", task_id=task_id)
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.status == "proposed"
    assert candidate.authority_level is AuthorityLevel.L3
    assert candidate.source_type is SourceType.EXPLORE
    assert candidate.suggested_expected is None
    assert candidate.expected_basis is None
    assert candidate.citation is None
    assert candidate.project_id == "proj-1"
    assert candidate.task_id == task_id
    assert result.model_dump_json() == before


# ---------------------------------------------------------------- 文档 / digest 一致性


def test_upgrade_doc_and_digest_record_current_pins() -> None:
    assert UPGRADE_DOC.is_file(), f"缺少升级演练文档：{UPGRADE_DOC}"
    doc = UPGRADE_DOC.read_text(encoding="utf-8")
    for token in (
        "browser-use==0.11.1",
        "playwright==1.56.0",
        "chromium-1194",
        "docker/runner.digest",
        "uv lock",
        "pydantic-settings",
        "enable_default_extensions",
        "downloads_path",
        "/tmp",
        "browser_use_unavailable",
        "driver_unavailable",
        "llm_not_configured",
    ):
        assert token in doc, f"docs/operations/browser-use-upgrade.md 缺少当前口径 {token!r}"

    assert DIGEST_FILE.is_file(), f"缺少镜像 digest 记录：{DIGEST_FILE}"
    payload = json.loads(DIGEST_FILE.read_text(encoding="utf-8"))
    for field in ("status", "image", "tag", "repo_digest", "image_id", "recorded_at", "source"):
        assert field in payload, f"docker/runner.digest 缺少字段 {field!r}"
    assert payload["image"] == "traceproof-runner"
    assert payload["tag"] == "local"
    assert payload["status"] in {"pending", "recorded"}
    assert isinstance(payload["source"], str) and payload["source"]
    if payload["status"] == "pending":
        assert payload["repo_digest"] is None
        assert payload["image_id"] is None
        assert payload["recorded_at"] is None
    else:
        assert payload["repo_digest"] or payload["image_id"], "recorded 状态必须写入真实 digest"
        assert isinstance(payload["recorded_at"], str) and payload["recorded_at"]
        assert isinstance(payload["image_id"], str) and re.fullmatch(
            r"sha256:[0-9a-f]{64}", payload["image_id"]
        ), f"recorded 状态 image_id 必须为完整 sha256:...：{payload['image_id']!r}"
        if payload["repo_digest"] is not None:
            assert isinstance(payload["repo_digest"], str) and re.fullmatch(
                r"[^\s@]+@sha256:[0-9a-f]{64}", payload["repo_digest"]
            ), f"repo_digest 格式非法：{payload['repo_digest']!r}"
        local_image_id = _local_docker_image_id()
        if local_image_id is not None:
            assert payload["image_id"] == local_image_id, (
                "docker/runner.digest 的 image_id 与本机 traceproof-runner:local 真实 Id 不一致："
                f"{payload['image_id']!r} != {local_image_id!r}"
            )

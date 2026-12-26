"""CaseSpec → 可执行 pytest 用例（T3-8 / G3-6）。

确定性编译器（不调用 LLM）：把意图级的 `CaseSpec` 编译为两份产物：

- `runner_case`：`traceproof_runner` 用例 JSON（`steps` + `assertions`），dry-run 直接交给
  MS2 Runner 执行（落盘前用 `traceproof_runner.case.load_case_data` 校验）；
- `test_case.py`：pytest 可收集的测试文件，内嵌 runner case JSON，调用
  `traceproof_runner.runner.run_cases` 在 demo SUT 上执行。

编排约定（CaseSpec 不锁死选择器，编译器只做确定性映射）：

- `step.action`：先与 Runner 动作动词精确匹配（`goto` / `click` / `fill` / `check` / `uncheck` /
  `wait_selector` / `wait_text` / `wait_url` / `wait_ms` / `checkpoint`），否则按关键词别名表做最长前缀匹配
  （如「打开登录页」→ `goto`、「点击提交」→ `click`）；无法映射 → `CompileError`；
- `goto.target` 必须是站内路由（`/` 开头）；其余动作的 `target` 作为 CSS 选择器；
- 步骤参数从 `step.input` 读取：`fill` → `value`、`wait_text` → `contains`、`wait_url` → `pattern`、
  `wait_ms` → `ms`、`checkpoint` → `name` / `selector`，以及可选的 `timeout_ms`；
- 断言 `kind` 仅支持 Runner 可求值的 `ui_text` / `ui_state` / `network` / `api_json`；
  `db` / `log` / `visual` 当前 Runner 无法求值 → 编译期报错（不静默降级）；
- `CaseSpec` 没有 `extract` / `probe` 字段：`network` 取 `status`、`api_json` 取 `body`、
  `ui_state` 探针 `visible`（均为 Runner 默认值，显式写入产物）。
"""

from __future__ import annotations

import ast
import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from traceproof.core.contracts.base import content_hash
from traceproof.core.contracts.case_spec import Assertion, CaseSpec, CaseStep
from traceproof.core.contracts.enums import AssertionKind, GuardStage
from traceproof_runner.case import CaseLoadError, load_case_data

COMPILER_VERSION = "compiler.v0"
RUNNER_CONTRACT = "traceproof_runner.v0"
DEFAULT_ENV = "demo"
DEFAULT_BASE_URL = "http://127.0.0.1:8790"
DEFAULT_TIMEOUT_S = 120.0
_RUNNER_CASE_CONST = "_RUNNER_CASE_JSON"

_RUNNER_STEP_ACTIONS = (
    "goto",
    "click",
    "fill",
    "check",
    "uncheck",
    "wait_selector",
    "wait_text",
    "wait_url",
    "wait_ms",
    "checkpoint",
)

# 自然语言动作 → Runner 动词（最长前缀优先，避免「选中」抢走「取消选中」）。
_STEP_KEYWORDS: dict[str, tuple[str, ...]] = {
    "goto": ("goto", "open", "visit", "navigate", "open_page", "打开", "访问", "进入", "跳转", "前往"),
    "click": ("click", "点击", "单击", "选择", "select", "choose", "press", "提交订单"),
    "fill": ("fill", "type", "输入", "填写"),
    "check": ("check", "勾选", "选中"),
    "uncheck": ("uncheck", "取消勾选", "取消选中"),
    "wait_selector": ("wait_selector", "wait", "等待元素", "等待出现", "等待"),
    "wait_text": ("wait_text", "等待文本", "等待文字"),
    "wait_url": ("wait_url", "等待跳转", "等待地址"),
    "wait_ms": ("wait_ms", "等待毫秒"),
    "checkpoint": ("checkpoint", "检查点", "快照"),
}
_STEP_KEYWORDS_BY_LENGTH: tuple[tuple[str, str], ...] = tuple(
    sorted(
        ((keyword, verb) for verb, keywords in _STEP_KEYWORDS.items() for keyword in keywords),
        key=lambda item: (-len(item[0]), item[0]),
    )
)

_RUNNER_ASSERTION_KINDS = frozenset(
    {
        AssertionKind.UI_TEXT,
        AssertionKind.UI_STATE,
        AssertionKind.NETWORK,
        AssertionKind.API_JSON,
    }
)
_SETTLE_STEP_TIMEOUT_MS = 10_000


class CompileError(ValueError):
    """CaseSpec 无法确定性编译为 Runner 用例（路由层映射为 `invalid_input`）。"""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details: dict[str, Any] = dict(details or {})


def ensure_ready(spec: CaseSpec, stage: GuardStage | str) -> None:
    """空断言守卫（T3-7 冻结接口；延迟导入，避免并行 lane 落盘顺序耦合）。"""
    from traceproof.generation.guards import ensure_assertions_ready

    ensure_assertions_ready(spec, stage)


def spec_path_for(case_id: str, version: int) -> str:
    """cases-repo 内 `spec.json` 的相对路径。"""
    return f"cases/{case_id}/v{version}/spec.json"


def test_path_for(case_id: str, version: int) -> str:
    """cases-repo 内生成测试文件的相对路径。"""
    return f"cases/{case_id}/v{version}/test_case.py"


def spec_json_text(spec: CaseSpec) -> str:
    """写入 `spec.json` 的确定性文本（键排序、2 空格缩进、UTF-8 原文、换行结尾）。"""
    payload = spec.model_dump(mode="json")
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def resolve_step_action(action: str) -> str:
    """把意图级动作文本映射为 Runner 动作动词；无法映射抛 `CompileError`。"""
    literal = action.strip().lower()
    if literal in _RUNNER_STEP_ACTIONS:
        return literal
    for keyword, verb in _STEP_KEYWORDS_BY_LENGTH:
        if literal == keyword or literal.startswith(keyword):
            return verb
    raise CompileError(
        f"无法把步骤动作 {action!r} 映射为 Runner 动作（可用动作：{', '.join(_RUNNER_STEP_ACTIONS)}）",
        details={"action": action, "supported_actions": list(_RUNNER_STEP_ACTIONS)},
    )


def _non_empty_str(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _require_selector(step: CaseStep, verb: str, target: str) -> str:
    if not target:
        raise CompileError(
            f"步骤 {step.key}（{verb}）缺少目标选择器：target 不能为空",
            details={"step_key": step.key, "action": step.action, "verb": verb},
        )
    return target


def _compile_step(step: CaseStep) -> dict[str, Any]:
    verb = resolve_step_action(step.action)
    target = (step.target or "").strip()
    data = dict(step.input or {})
    out: dict[str, Any] = {"key": step.key, "action": verb}

    if verb == "goto":
        if not target.startswith("/"):
            raise CompileError(
                f"步骤 {step.key} 的 goto target 必须是站内路由（以 / 开头）：{target!r}",
                details={"step_key": step.key, "action": step.action, "target": target},
            )
        out["target"] = target
    elif verb in ("click", "check", "uncheck", "wait_selector"):
        out["target"] = _require_selector(step, verb, target)
    elif verb == "fill":
        out["target"] = _require_selector(step, verb, target)
        value = data.get("value")
        if not isinstance(value, str):
            raise CompileError(
                f"步骤 {step.key} 的 fill 需要 input.value（字符串）",
                details={"step_key": step.key, "action": step.action},
            )
        out["value"] = value
    elif verb == "wait_text":
        out["target"] = _require_selector(step, verb, target)
        contains = data.get("contains")
        if not isinstance(contains, str) or not contains:
            raise CompileError(
                f"步骤 {step.key} 的 wait_text 需要 input.contains（非空字符串）",
                details={"step_key": step.key, "action": step.action},
            )
        out["contains"] = contains
    elif verb == "wait_url":
        pattern = _non_empty_str(data.get("pattern")) or target
        if not pattern:
            raise CompileError(
                f"步骤 {step.key} 的 wait_url 需要 target 或 input.pattern",
                details={"step_key": step.key, "action": step.action},
            )
        out["pattern"] = pattern
    elif verb == "wait_ms":
        ms = data.get("ms")
        if isinstance(ms, bool) or not isinstance(ms, int) or ms < 0:
            raise CompileError(
                f"步骤 {step.key} 的 wait_ms 需要 input.ms（非负整数）",
                details={"step_key": step.key, "action": step.action},
            )
        out["ms"] = ms
    else:  # checkpoint
        name = _non_empty_str(data.get("name")) or target or step.key
        selector = _non_empty_str(data.get("selector")) or _require_selector(step, verb, target)
        out["name"] = name
        out["selector"] = selector

    timeout_ms = data.get("timeout_ms")
    if timeout_ms is not None:
        if isinstance(timeout_ms, bool) or not isinstance(timeout_ms, int) or timeout_ms <= 0:
            raise CompileError(
                f"步骤 {step.key} 的 input.timeout_ms 必须是正整数",
                details={"step_key": step.key, "action": step.action},
            )
        out["timeout_ms"] = timeout_ms
    return out


def _compile_assertion(item: Assertion) -> dict[str, Any]:
    if item.kind not in _RUNNER_ASSERTION_KINDS:
        supported = " / ".join(sorted(kind.value for kind in _RUNNER_ASSERTION_KINDS))
        raise CompileError(
            f"断言 {item.key} 的 kind={item.kind.value} 当前 Runner 无法求值（支持 {supported}）",
            details={"assertion_key": item.key, "kind": item.kind.value},
        )
    target = item.target.strip()
    if not target:
        raise CompileError(
            f"断言 {item.key} 缺少检查对象（target 不能为空）",
            details={"assertion_key": item.key, "kind": item.kind.value},
        )
    out: dict[str, Any] = {
        "key": item.key,
        "kind": item.kind.value,
        "target": target,
        "comparator": item.comparator.value,
        "expected": item.expected,
    }
    if item.step_key is not None:
        out["step_key"] = item.step_key
    if item.kind is AssertionKind.UI_STATE:
        out["probe"] = "visible"
    elif item.kind is AssertionKind.NETWORK:
        out["extract"] = "status"
    elif item.kind is AssertionKind.API_JSON:
        out["extract"] = "body"
    return out


def build_runner_case(spec: CaseSpec) -> dict[str, Any]:
    """编译为 Runner 用例 JSON（已通过 `load_case_data` 校验，可直接交给 `run_cases`）。"""
    steps = [_compile_step(step) for step in spec.steps]
    assertions = [_compile_assertion(item) for item in spec.assertions]
    raw: dict[str, Any] = {
        "case_id": spec.case_id,
        "case_version": spec.version,
        "title": spec.title,
        "env": DEFAULT_ENV,
        "data": dict(spec.data),
        "steps": steps,
        "assertions": assertions,
    }
    if spec.notes:
        raw["notes"] = spec.notes
    try:
        load_case_data(raw, source=f"{spec.case_id}@v{spec.version}")
    except (CaseLoadError, ValueError) as exc:
        raise CompileError(
            f"编译产物未通过 Runner 用例校验：{exc}",
            details={"case_id": spec.case_id, "version": spec.version},
        ) from exc
    return raw


def runner_case_json(runner_case: dict[str, Any]) -> str:
    """Runner 用例 JSON 的确定性文本（与内嵌进 test_case.py 的内容一致）。"""
    return json.dumps(runner_case, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


_TEST_SOURCE_TEMPLATE = '''"""traceproof 编译产物：{case_id} v{version}（test_case.py，自动生成，请勿手改）。

来源：cases/{case_id}/v{version}/spec.json（spec_hash={spec_hash}）
编译：{compiler_version} / runner_contract={runner_contract}

执行：
    TRACEPROOF_DEMO_BASE_URL=http://127.0.0.1:8790 pytest cases/{case_id}/v{version}/test_case.py

环境变量：
    TRACEPROOF_DEMO_BASE_URL  demo SUT 基地址（默认 {default_base_url}）
    TRACEPROOF_CASE_TIMEOUT_S 单用例超时秒数（默认 {default_timeout_s}）
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from pathlib import Path

CASE_ID = {case_id_literal}
CASE_VERSION = {version}
SPEC_HASH = {spec_hash_literal}
COMPILER_VERSION = {compiler_version_literal}
RUNNER_CONTRACT = {runner_contract_literal}
RUNNER_CASE_SOURCE = "cases/{case_id}/v{version}/spec.json"
_RUNNER_CASE_JSON = {runner_case_literal}


def runner_case_dict() -> dict:
    """编译产物内嵌的 Runner 用例 JSON（dry-run 直接执行这份定义）。"""
    return json.loads(_RUNNER_CASE_JSON)


def build_case():
    """构建 Runner 用例定义（经 traceproof_runner 校验）。"""
    from traceproof_runner.case import load_case_data

    return load_case_data(runner_case_dict(), source=f"{{CASE_ID}}@v{{CASE_VERSION}}/test_case.py")


def base_url() -> str:
    """demo SUT 基地址（`TRACEPROOF_DEMO_BASE_URL` 优先）。"""
    return os.environ.get("TRACEPROOF_DEMO_BASE_URL", {default_base_url_literal}).rstrip("/")


def run_once(url: str | None = None, attempt: int = 1) -> dict:
    """在 demo SUT 上执行一次 Runner，返回 raw_result。"""
    from traceproof_runner.runner import RunnerOptions, run_cases

    timeout_s = float(os.environ.get("TRACEPROOF_CASE_TIMEOUT_S", {default_timeout_s_literal}))
    case = build_case()
    with tempfile.TemporaryDirectory(prefix="traceproof-compiled-") as out_dir:
        results = asyncio.run(
            run_cases(
                [case],
                base_url=(url or base_url()),
                out_dir=out_dir,
                env={default_env_literal},
                options=RunnerOptions(default_timeout_s=timeout_s),
                attempt=attempt,
            )
        )
    return results[0]


def test_spec_snapshot_present() -> None:
    """同目录 spec.json 必须存在且与内嵌定义同一用例版本。"""
    spec_file = Path(__file__).with_name("spec.json")
    assert spec_file.is_file(), f"缺少 spec.json：{{spec_file}}"
    spec = json.loads(spec_file.read_text(encoding="utf-8"))
    assert spec["case_id"] == CASE_ID
    assert spec["version"] == CASE_VERSION


def test_case_passes_on_demo_sut() -> None:
    """在 demo SUT 上执行编译产物：Runner 完成且全部断言 matched 才算通过。"""
    from traceproof.evidence.assertions import evaluate_assertions

    raw = run_once()
    evaluations = evaluate_assertions(raw)
    unmet = [item for item in evaluations if item.get("status") != "matched"]
    assert raw.get("status") == "completed", raw.get("error")
    assert evaluations, "编译产物没有可求值断言（I1）"
    assert not unmet, unmet
'''


def render_test_source(
    spec: CaseSpec,
    *,
    runner_case: dict[str, Any],
    spec_hash: str,
    default_base_url: str = DEFAULT_BASE_URL,
    default_timeout_s: float = DEFAULT_TIMEOUT_S,
) -> str:
    """生成 pytest 可收集的 `test_case.py` 源码（内嵌 Runner 用例 JSON 与 spec_hash）。"""
    embedded_json = runner_case_json(runner_case)
    return _TEST_SOURCE_TEMPLATE.format(
        case_id=spec.case_id,
        version=spec.version,
        spec_hash=spec_hash,
        compiler_version=COMPILER_VERSION,
        runner_contract=RUNNER_CONTRACT,
        default_base_url=default_base_url,
        default_timeout_s=default_timeout_s,
        case_id_literal=repr(spec.case_id),
        spec_hash_literal=repr(spec_hash),
        compiler_version_literal=repr(COMPILER_VERSION),
        runner_contract_literal=repr(RUNNER_CONTRACT),
        default_base_url_literal=repr(default_base_url),
        default_timeout_s_literal=repr(default_timeout_s),
        default_env_literal=repr(DEFAULT_ENV),
        runner_case_literal=json.dumps(embedded_json, ensure_ascii=False),
    )


def extract_runner_case(test_source: str) -> dict[str, Any]:
    """从 `test_case.py` 取回内嵌的 Runner 用例 JSON（dry-run 执行的就是这份）。"""
    try:
        tree = ast.parse(test_source)
    except SyntaxError as exc:
        raise CompileError(f"test_case.py 语法错误：{exc}") from exc
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        names = [target.id for target in node.targets if isinstance(target, ast.Name)]
        if _RUNNER_CASE_CONST not in names:
            continue
        try:
            payload = ast.literal_eval(node.value)
        except (ValueError, SyntaxError) as exc:
            raise CompileError(f"test_case.py 的 {_RUNNER_CASE_CONST} 不是字面量：{exc}") from exc
        if not isinstance(payload, str):
            raise CompileError(f"test_case.py 的 {_RUNNER_CASE_CONST} 必须是 JSON 字符串")
        try:
            data = json.loads(payload)
        except json.JSONDecodeError as exc:
            raise CompileError(f"test_case.py 的 {_RUNNER_CASE_CONST} 不是合法 JSON：{exc}") from exc
        if not isinstance(data, dict):
            raise CompileError(f"test_case.py 的 {_RUNNER_CASE_CONST} 必须是 JSON 对象")
        return data
    raise CompileError(f"test_case.py 缺少 {_RUNNER_CASE_CONST} 定义")


@dataclass(frozen=True)
class CompiledCase:
    """一次编译的纯结果（不写盘；写盘由 `CasesRepo` 负责）。"""

    case_id: str
    version: int
    spec_hash: str
    spec_path: str
    test_path: str
    spec_text: str
    test_source: str
    runner_case: dict[str, Any] = field(repr=False)

    @property
    def spec_sha256(self) -> str:
        return hashlib.sha256(self.spec_text.encode("utf-8")).hexdigest()

    @property
    def test_sha256(self) -> str:
        return hashlib.sha256(self.test_source.encode("utf-8")).hexdigest()


def compile_case_spec(spec: CaseSpec, *, spec_hash: str | None = None) -> CompiledCase:
    """编译一个 `CaseSpec` 版本（纯函数，不写盘）。

    `spec_hash` 缺省为 `content_hash(spec)`（与 `CaseVersionRow.spec_hash` 同一规则）。
    """
    digest = spec_hash or content_hash(spec)
    runner_case = build_runner_case(spec)
    return CompiledCase(
        case_id=spec.case_id,
        version=spec.version,
        spec_hash=digest,
        spec_path=spec_path_for(spec.case_id, spec.version),
        test_path=test_path_for(spec.case_id, spec.version),
        spec_text=spec_json_text(spec),
        test_source=render_test_source(spec, runner_case=runner_case, spec_hash=digest),
        runner_case=runner_case,
    )


__all__ = [
    "COMPILER_VERSION",
    "DEFAULT_BASE_URL",
    "DEFAULT_ENV",
    "DEFAULT_TIMEOUT_S",
    "RUNNER_CONTRACT",
    "CompileError",
    "CompiledCase",
    "build_runner_case",
    "compile_case_spec",
    "ensure_ready",
    "extract_runner_case",
    "render_test_source",
    "resolve_step_action",
    "runner_case_json",
    "spec_json_text",
    "spec_path_for",
    "test_path_for",
]

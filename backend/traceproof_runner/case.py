"""Runner 用例定义与校验（`traceproof_runner.v0`）。

用例是“一条 `case_version` 的可执行快照”：声明式步骤 + 断言清单。Runner 只负责
**执行步骤、采集证据、解析断言 actual**，不判定 pass / fail / cannot_verify——判定由
控制面的断言引擎与判定引擎（`traceproof.evidence`，G2-3）完成。

步骤动作（action）：
- `goto`：`target` 为相对 base_url 的路径；
- `click` / `check` / `uncheck` / `wait_selector`：`target` 为选择器；
- `fill`：`target` + `value`；
- `wait_text`：`target` + `contains`（等待元素文本包含该串）；
- `wait_url`：`pattern`（等待 URL 匹配）；
- `wait_ms`：`ms`（等待毫秒）；
- `checkpoint`：`name` + 可选 `selector`（文本检查点，记录当前文本）。

断言（assertions）：
- `ui_text`：`target` 为选择器，读取元素可见文本；
- `ui_state`：`target` 为选择器，`probe` ∈ visible / hidden / enabled / disabled / checked；
- `network`：`target` 为 `METHOD /path`，`extract` 可省略（默认 `status`）或
  `status` / `request.body` / `request.<header>` / `response.<header>`；
- `api_json`：`target` 为 `METHOD /path`，`extract` 为 `body.<dotted.path>`（响应 JSON）。

`expected` 省略 / 为 null 表示空断言（由判定引擎判 `cannot_verify / expected_missing`）。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

CASE_ID_PATTERN = r"^TC-[A-Z0-9][A-Z0-9-]{2,}$"
ASSERTION_KEY_PATTERN = r"^a\d+$"
STEP_KEY_PATTERN = r"^s\d+$"

STEP_FIELDS: dict[str, frozenset[str]] = {
    "goto": frozenset({"target"}),
    "click": frozenset({"target"}),
    "fill": frozenset({"target", "value"}),
    "check": frozenset({"target"}),
    "uncheck": frozenset({"target"}),
    "wait_selector": frozenset({"target"}),
    "wait_text": frozenset({"target", "contains"}),
    "wait_url": frozenset({"pattern"}),
    "wait_ms": frozenset({"ms"}),
    "checkpoint": frozenset({"name", "selector"}),
}
ASSERTION_KINDS = frozenset({"ui_text", "ui_state", "network", "api_json"})
COMPARATORS = frozenset({"eq", "neq", "contains", "not_contains", "regex", "gte", "lte", "exists"})
UI_STATE_PROBES = frozenset({"visible", "hidden", "enabled", "disabled", "checked"})
NETWORK_EXTRACT_ROOTS = frozenset({"status", "request", "response"})
CAPTURE_FIELDS = frozenset({"screenshot", "dom", "network", "console", "trace"})
CASE_TOP_FIELDS = frozenset(
    {
        "case_id",
        "case_version",
        "title",
        "env",
        "timeout_s",
        "data",
        "capture",
        "steps",
        "assertions",
        "notes",
    }
)


class CaseLoadError(ValueError):
    """用例文件格式不合法（runner 直接拒绝，不进入执行）。"""


@dataclass(frozen=True)
class CaseStep:
    key: str
    action: str
    target: str | None = None
    value: str | None = None
    contains: str | None = None
    pattern: str | None = None
    ms: float | None = None
    name: str | None = None
    selector: str | None = None
    timeout_ms: float | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"key": self.key, "action": self.action}
        for name in ("target", "value", "contains", "pattern", "ms", "name", "selector", "timeout_ms"):
            value = getattr(self, name)
            if value is not None:
                data[name] = value
        return data


@dataclass(frozen=True)
class CaseAssertion:
    key: str
    kind: str
    target: str
    comparator: str = "eq"
    expected: Any = None
    step_key: str | None = None
    extract: str | None = None
    probe: str = "visible"
    timeout_ms: float | None = None

    @property
    def has_expected(self) -> bool:
        return self.expected is not None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "key": self.key,
            "kind": self.kind,
            "target": self.target,
            "comparator": self.comparator,
            "expected": self.expected,
            "step_key": self.step_key,
            "extract": self.extract,
            "probe": self.probe,
        }
        if self.timeout_ms is not None:
            data["timeout_ms"] = self.timeout_ms
        return data


@dataclass(frozen=True)
class CaptureOptions:
    screenshot: bool = True
    dom: bool = True
    network: bool = True
    console: bool = True
    trace: bool = True

    def to_dict(self) -> dict[str, bool]:
        return {
            "screenshot": self.screenshot,
            "dom": self.dom,
            "network": self.network,
            "console": self.console,
            "trace": self.trace,
        }


@dataclass(frozen=True)
class CaseDefinition:
    case_id: str
    title: str
    steps: tuple[CaseStep, ...]
    assertions: tuple[CaseAssertion, ...] = ()
    case_version: int = 1
    env: str | None = None
    timeout_s: float | None = None
    data: dict[str, Any] = field(default_factory=dict)
    capture: CaptureOptions = field(default_factory=CaptureOptions)
    notes: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """序列化为 ``load_case_data`` 可无损回读的用例定义。"""
        data: dict[str, Any] = {
            "case_id": self.case_id,
            "case_version": self.case_version,
            "title": self.title,
            "steps": [step.to_dict() for step in self.steps],
            "assertions": [assertion.to_dict() for assertion in self.assertions],
            "data": dict(self.data),
            "capture": self.capture.to_dict(),
        }
        if self.env is not None:
            data["env"] = self.env
        if self.timeout_s is not None:
            data["timeout_s"] = self.timeout_s
        if self.notes is not None:
            data["notes"] = self.notes
        return data


def parse_shard(spec: str) -> tuple[int, int]:
    """解析 `i/n`（0 起始），不合法抛 `CaseLoadError`。"""
    match = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*", spec or "")
    if not match:
        raise CaseLoadError(f"--shard 需要 i/n 形式（如 0/2），收到：{spec!r}")
    index, total = int(match.group(1)), int(match.group(2))
    if total < 1:
        raise CaseLoadError(f"分片总数必须 ≥ 1，收到：{spec!r}")
    if not 0 <= index < total:
        raise CaseLoadError(f"分片序号需满足 0 ≤ i < n，收到：{spec!r}")
    return index, total


def shard_items(items: list[Any], index: int, total: int) -> list[Any]:
    """轮询分片：第 i 个分片拿到 `items[i::total]`。"""
    if total < 1:
        raise CaseLoadError("分片总数必须 ≥ 1")
    if not 0 <= index < total:
        raise CaseLoadError(f"分片序号需满足 0 ≤ i < n，收到 {index}/{total}")
    return list(items[index::total])


def _positive_number(value: Any, where: str, *, allow_zero: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CaseLoadError(f"{where} 必须是数字")
    number = float(value)
    if number < 0 or (number == 0 and not allow_zero):
        raise CaseLoadError(f"{where} 必须是{'非负' if allow_zero else '正'}数")
    return number


def _parse_step(raw: Any, position: int) -> CaseStep:
    where = f"steps[{position}]"
    if not isinstance(raw, dict):
        raise CaseLoadError(f"{where} 必须是对象")
    action = raw.get("action")
    if not isinstance(action, str) or action not in STEP_FIELDS:
        allowed = ", ".join(sorted(STEP_FIELDS))
        raise CaseLoadError(f"{where}.action 不合法（{action!r}）；可选：{allowed}")
    key = raw.get("key")
    if not isinstance(key, str) or not re.fullmatch(STEP_KEY_PATTERN, key):
        raise CaseLoadError(f"{where}.key 必须形如 s1 / s2")
    allowed_keys = {"key", "action", "timeout_ms"} | STEP_FIELDS[action]
    unknown = sorted(set(raw) - allowed_keys)
    if unknown:
        raise CaseLoadError(f"{where}（{key}）含未知字段：{unknown}")
    for field_name in STEP_FIELDS[action]:
        if field_name not in raw:
            raise CaseLoadError(f"{where}（{key}）动作 {action} 缺少字段 {field_name}")
    timeout_ms = raw.get("timeout_ms")
    timeout_value = _positive_number(timeout_ms, f"{where}.timeout_ms") if timeout_ms is not None else None
    if action == "wait_ms":
        ms = _positive_number(raw["ms"], f"{where}.ms", allow_zero=True)
        return CaseStep(key=key, action=action, ms=ms, timeout_ms=timeout_value)
    if action == "checkpoint":
        name = raw["name"]
        if not isinstance(name, str) or not name.strip():
            raise CaseLoadError(f"{where}.name 必须是非空字符串")
        selector = raw.get("selector")
        if selector is not None and (not isinstance(selector, str) or not selector.strip()):
            raise CaseLoadError(f"{where}.selector 必须是非空字符串")
        return CaseStep(
            key=key, action=action, name=name.strip(), selector=selector, timeout_ms=timeout_value
        )
    if action == "wait_text":
        target, contains = raw["target"], raw["contains"]
        if not isinstance(target, str) or not target.strip():
            raise CaseLoadError(f"{where}.target 必须是非空字符串")
        if not isinstance(contains, str) or contains == "":
            raise CaseLoadError(f"{where}.contains 必须是非空字符串")
        return CaseStep(key=key, action=action, target=target, contains=contains, timeout_ms=timeout_value)
    if action == "wait_url":
        pattern = raw["pattern"]
        if not isinstance(pattern, str) or not pattern.strip():
            raise CaseLoadError(f"{where}.pattern 必须是非空字符串")
        return CaseStep(key=key, action=action, pattern=pattern, timeout_ms=timeout_value)
    if action == "fill":
        target, value = raw["target"], raw["value"]
        if not isinstance(target, str) or not target.strip():
            raise CaseLoadError(f"{where}.target 必须是非空字符串")
        if not isinstance(value, str):
            raise CaseLoadError(f"{where}.value 必须是字符串")
        return CaseStep(key=key, action=action, target=target, value=value, timeout_ms=timeout_value)
    target = raw["target"]
    if not isinstance(target, str) or not target.strip():
        raise CaseLoadError(f"{where}.target 必须是非空字符串")
    return CaseStep(key=key, action=action, target=target, timeout_ms=timeout_value)


def _parse_assertion(raw: Any, position: int) -> CaseAssertion:
    where = f"assertions[{position}]"
    if not isinstance(raw, dict):
        raise CaseLoadError(f"{where} 必须是对象")
    unknown = sorted(
        set(raw)
        - {"key", "kind", "target", "step_key", "comparator", "expected", "extract", "probe", "timeout_ms"}
    )
    if unknown:
        raise CaseLoadError(f"{where} 含未知字段：{unknown}")
    key = raw.get("key")
    if not isinstance(key, str) or not re.fullmatch(ASSERTION_KEY_PATTERN, key):
        raise CaseLoadError(f"{where}.key 必须形如 a1 / a2")
    kind = raw.get("kind")
    if kind not in ASSERTION_KINDS:
        raise CaseLoadError(f"{where}.kind 不合法（{kind!r}）；可选：{', '.join(sorted(ASSERTION_KINDS))}")
    target = raw.get("target")
    if not isinstance(target, str) or not target.strip():
        raise CaseLoadError(f"{where}.target 必须是非空字符串")
    comparator = raw.get("comparator", "eq")
    if comparator not in COMPARATORS:
        raise CaseLoadError(f"{where}.comparator 不合法（{comparator!r}）")
    step_key = raw.get("step_key")
    if step_key is not None and (
        not isinstance(step_key, str) or not re.fullmatch(STEP_KEY_PATTERN, step_key)
    ):
        raise CaseLoadError(f"{where}.step_key 必须形如 s1")
    extract = raw.get("extract")
    if extract is not None:
        if kind not in ("network", "api_json"):
            raise CaseLoadError(f"{where}.extract 只适用于 network / api_json 断言")
        if not isinstance(extract, str) or not extract.strip():
            raise CaseLoadError(f"{where}.extract 必须是非空字符串")
        root = extract.split(".", 1)[0]
        if kind == "network" and root not in NETWORK_EXTRACT_ROOTS:
            raise CaseLoadError(f"{where}.extract 需以 status / request / response 开头")
        if kind == "api_json" and root != "body":
            raise CaseLoadError(f"{where}.extract 需形如 body.<字段路径>")
    if kind in ("network", "api_json") and not re.fullmatch(r"[A-Z]+ +\S.*", target.strip()):
        raise CaseLoadError(f"{where}.target 需形如 'POST /api/orders'")
    probe = raw.get("probe", "visible")
    if kind == "ui_state" and probe not in UI_STATE_PROBES:
        raise CaseLoadError(f"{where}.probe 不合法（{probe!r}）")
    timeout_ms = raw.get("timeout_ms")
    timeout_value = _positive_number(timeout_ms, f"{where}.timeout_ms") if timeout_ms is not None else None
    return CaseAssertion(
        key=key,
        kind=kind,
        target=target.strip(),
        comparator=comparator,
        expected=raw.get("expected"),
        step_key=step_key,
        extract=extract,
        probe=probe,
        timeout_ms=timeout_value,
    )


def _parse_capture(raw: Any) -> CaptureOptions:
    if raw is None:
        return CaptureOptions()
    if not isinstance(raw, dict):
        raise CaseLoadError("capture 必须是对象")
    unknown = sorted(set(raw) - CAPTURE_FIELDS)
    if unknown:
        raise CaseLoadError(f"capture 含未知字段：{unknown}（可选：{', '.join(sorted(CAPTURE_FIELDS))}）")
    values: dict[str, bool] = {}
    for name, value in raw.items():
        if not isinstance(value, bool):
            raise CaseLoadError(f"capture.{name} 必须是布尔值")
        values[name] = value
    return CaptureOptions(**values)


def load_case_data(raw: Any, source: str = "<case>") -> CaseDefinition:
    """校验并构建用例定义。"""
    if not isinstance(raw, dict):
        raise CaseLoadError(f"{source}: 用例顶层必须是对象")
    unknown = sorted(set(raw) - CASE_TOP_FIELDS)
    if unknown:
        raise CaseLoadError(f"{source}: 含未知字段 {unknown}")
    case_id = raw.get("case_id")
    if not isinstance(case_id, str) or not re.fullmatch(CASE_ID_PATTERN, case_id):
        raise CaseLoadError(f"{source}: case_id 需形如 TC-SETTLE-01")
    title = raw.get("title")
    if not isinstance(title, str) or not title.strip():
        raise CaseLoadError(f"{source}: title 必须是非空字符串")
    version = raw.get("case_version", 1)
    if isinstance(version, bool) or not isinstance(version, int) or not 1 <= version <= 9999:
        raise CaseLoadError(f"{source}: case_version 必须是 1–9999 的整数")
    timeout_s = raw.get("timeout_s")
    timeout_value = _positive_number(timeout_s, f"{source}: timeout_s") if timeout_s is not None else None
    data = raw.get("data", {})
    if not isinstance(data, dict):
        raise CaseLoadError(f"{source}: data 必须是对象")
    steps_raw = raw.get("steps")
    if not isinstance(steps_raw, list) or not steps_raw:
        raise CaseLoadError(f"{source}: steps 必须是非空数组")
    steps = tuple(_parse_step(item, index) for index, item in enumerate(steps_raw))
    step_keys = [step.key for step in steps]
    if len(set(step_keys)) != len(step_keys):
        raise CaseLoadError(f"{source}: steps.key 不得重复")
    assertions_raw = raw.get("assertions", [])
    if not isinstance(assertions_raw, list):
        raise CaseLoadError(f"{source}: assertions 必须是数组")
    assertions = tuple(_parse_assertion(item, index) for index, item in enumerate(assertions_raw))
    assertion_keys = [item.key for item in assertions]
    if len(set(assertion_keys)) != len(assertion_keys):
        raise CaseLoadError(f"{source}: assertions.key 不得重复")
    for item in assertions:
        if item.step_key is not None and item.step_key not in set(step_keys):
            raise CaseLoadError(f"{source}: 断言 {item.key} 引用了不存在的步骤 {item.step_key}")
    env = raw.get("env")
    if env is not None and (not isinstance(env, str) or not env.strip()):
        raise CaseLoadError(f"{source}: env 必须是非空字符串")
    notes = raw.get("notes")
    if notes is not None and not isinstance(notes, str):
        raise CaseLoadError(f"{source}: notes 必须是字符串")
    return CaseDefinition(
        case_id=case_id,
        case_version=version,
        title=title.strip(),
        steps=steps,
        assertions=assertions,
        env=env.strip() if env else None,
        timeout_s=timeout_value,
        data=data,
        capture=_parse_capture(raw.get("capture")),
        notes=notes,
    )


def load_case_file(path: str | Path) -> CaseDefinition:
    """读取用例文件（JSON）。兼容 `case.json` 与带 `steps/assertions` 的单文件定义。"""
    case_path = Path(path)
    try:
        raw = json.loads(case_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CaseLoadError(f"无法读取用例 {case_path}：{exc}") from exc
    return load_case_data(raw, source=str(case_path))


def iter_case_files(cases_dir: str | Path) -> list[Path]:
    """列出用例目录下的全部 `*/case.json`（或传入单个文件）。按路径排序，保证稳定。"""
    root = Path(cases_dir)
    if root.is_file():
        return [root]
    if not root.is_dir():
        raise CaseLoadError(f"用例目录不存在：{root}")
    return sorted(root.glob("*/case.json"))


__all__ = [
    "ASSERTION_KINDS",
    "CAPTURE_FIELDS",
    "CASE_TOP_FIELDS",
    "COMPARATORS",
    "NETWORK_EXTRACT_ROOTS",
    "STEP_FIELDS",
    "UI_STATE_PROBES",
    "CaptureOptions",
    "CaseAssertion",
    "CaseDefinition",
    "CaseLoadError",
    "CaseStep",
    "iter_case_files",
    "load_case_data",
    "load_case_file",
    "parse_shard",
    "shard_items",
]

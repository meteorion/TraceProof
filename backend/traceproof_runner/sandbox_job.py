"""沙箱容器内 runner 的 job 协议（MS5 T5-6）。

生产执行时 :class:`traceproof.runners.sandbox.SandboxRunner` 在一次性 Docker 容器内运行
本模块（``python -m traceproof_runner.sandbox_job``），不挂载任何宿主目录：

- 宿主把 JSON job 经 stdin 写入容器（容器以 ``docker run -i`` 启动）；
- 容器在 tmpfs 的 ``/tmp/...`` 下真实执行 ``execute_manifest``（run 回归）或
  ``run_cases``（旧 cases 目录执行），Playwright/Chromium 经沙箱出网代理访问目标；
- 容器把执行结果与 out_dir 下全部证据文件（相对路径 + base64）序列化为单行 JSON
  写到 stdout；``raw_result.json`` 也作为证据文件传输。

宿主侧辅助函数负责解析 stdout、校验相对路径、把文件安全落到本地临时 out_dir，
并把 ``AttemptResult.evidence_dir`` 从容器路径重映射到本地目录。模块只依赖
``traceproof_runner``，不导入控制面 ``traceproof``。
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import sys
import traceback
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from traceproof_runner.batch import (
    RunExecutionResult,
    execute_manifest,
)
from traceproof_runner.case import CaseDefinition, load_case_data
from traceproof_runner.runner import RunnerOptions, run_cases

SANDBOX_JOB_PROTOCOL = "traceproof_sandbox_job.v1"
DEFAULT_CONTAINER_OUT_DIR = "/tmp/traceproof-run"
JOB_MODES = ("manifest", "cases")


class SandboxJobError(ValueError):
    """沙箱 job 请求/输出不合法。"""


# ------------------------------------------------------------------ 序列化辅助


def runner_options_to_dict(options: RunnerOptions) -> dict[str, Any]:
    return {
        "headless": options.headless,
        "channel": options.channel,
        "default_timeout_s": options.default_timeout_s,
        "step_timeout_ms": options.step_timeout_ms,
        "body_max_bytes": options.body_max_bytes,
        "max_network_entries": options.max_network_entries,
        "max_console_entries": options.max_console_entries,
        "capture_overrides": dict(options.capture_overrides),
    }


def runner_options_from_dict(raw: Mapping[str, Any] | None) -> RunnerOptions:
    if raw is None:
        return RunnerOptions()
    if not isinstance(raw, Mapping):
        raise SandboxJobError("options 必须是对象")
    allowed = {
        "headless",
        "channel",
        "default_timeout_s",
        "step_timeout_ms",
        "body_max_bytes",
        "max_network_entries",
        "max_console_entries",
        "capture_overrides",
    }
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise SandboxJobError(f"options 含未知字段：{unknown}")
    overrides = raw.get("capture_overrides", {})
    if overrides is None:
        overrides = {}
    if not isinstance(overrides, Mapping):
        raise SandboxJobError("options.capture_overrides 必须是对象")
    try:
        return RunnerOptions(
            headless=bool(raw.get("headless", True)),
            channel=raw.get("channel"),
            default_timeout_s=float(raw.get("default_timeout_s", 120.0)),
            step_timeout_ms=int(raw.get("step_timeout_ms", 10_000)),
            body_max_bytes=int(raw.get("body_max_bytes", 262144)),
            max_network_entries=int(raw.get("max_network_entries", 300)),
            max_console_entries=int(raw.get("max_console_entries", 500)),
            capture_overrides={str(k): bool(v) for k, v in overrides.items()},
        )
    except (TypeError, ValueError) as exc:
        raise SandboxJobError(f"options 非法：{exc}") from exc


def _validated_out_dir(value: Any) -> PurePosixPath:
    if not isinstance(value, str) or not value.strip() or "\x00" in value or "\\" in value:
        raise SandboxJobError("out_dir 必须是非空 POSIX 绝对路径字符串")
    posix = PurePosixPath(value)
    if ".." in posix.parts:
        raise SandboxJobError(f"out_dir 必须是绝对路径且不得包含 '..'：{value!r}")
    if not posix.is_absolute() or posix == PurePosixPath("/") or posix.as_posix() != value:
        raise SandboxJobError(f"out_dir 必须是规范的绝对路径：{value!r}")
    return posix


def _safe_relative_path(value: Any) -> PurePosixPath:
    if not isinstance(value, str) or not value or "\x00" in value or "\\" in value:
        raise SandboxJobError(f"证据文件相对路径非法：{value!r}")
    path = PurePosixPath(value)
    if (
        path.is_absolute()
        or not path.parts
        or any(part in ("", ".", "..") for part in path.parts)
        or path.as_posix() != value
    ):
        raise SandboxJobError(f"证据文件相对路径非法：{value!r}")
    return path


# ------------------------------------------------------------------ 容器内执行


def collect_evidence_files(root: Path) -> dict[str, bytes]:
    """收集 out_dir 下所有普通文件（跳过符号链接），键为 POSIX 相对路径。"""
    files: dict[str, bytes] = {}
    resolved_root = root.resolve()
    if not root.is_dir():
        return files
    for entry in sorted(root.rglob("*")):
        if entry.is_symlink() or not entry.is_file():
            continue
        resolved = entry.resolve()
        if not resolved.is_relative_to(resolved_root):
            continue
        rel = entry.relative_to(root).as_posix()
        files[rel] = entry.read_bytes()
    return files


def _encode_files(files: Mapping[str, bytes]) -> dict[str, str]:
    return {rel: base64.b64encode(data).decode("ascii") for rel, data in sorted(files.items())}


def _cases_from_payload(raw_cases: Any) -> list[CaseDefinition]:
    if not isinstance(raw_cases, list) or not raw_cases:
        raise SandboxJobError("job.cases 必须是非空数组")
    cases: list[CaseDefinition] = []
    for index, item in enumerate(raw_cases):
        try:
            cases.append(load_case_data(item, source=f"job.cases[{index}]"))
        except Exception as exc:  # noqa: BLE001 - 统一包装为协议错误
            raise SandboxJobError(f"job.cases[{index}] 非法：{exc}") from exc
    return cases


def _manifest_entries(raw_entries: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_entries, list) or not raw_entries:
        raise SandboxJobError("job.entries 必须是非空数组")
    entries: list[dict[str, Any]] = []
    for index, item in enumerate(raw_entries):
        if not isinstance(item, Mapping):
            raise SandboxJobError(f"job.entries[{index}] 必须是对象")
        try:
            case_id = str(item["case_id"])
            case_version = int(item["case_version"])
        except (KeyError, TypeError, ValueError) as exc:
            raise SandboxJobError(f"job.entries[{index}] 缺少 case_id/case_version") from exc
        entry: dict[str, Any] = {"case_id": case_id, "case_version": case_version}
        if item.get("priority") is not None:
            entry["priority"] = str(item["priority"])
        entries.append(entry)
    return entries


def _positive_float(payload: Mapping[str, Any], key: str, default: float) -> float:
    value = payload.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SandboxJobError(f"job.{key} 必须是数字")
    number = float(value)
    if number <= 0:
        raise SandboxJobError(f"job.{key} 必须大于 0")
    return number


def _non_negative_int(payload: Mapping[str, Any], key: str, default: int) -> int:
    value = payload.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise SandboxJobError(f"job.{key} 必须是非负整数")
    return value


def run_job_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    """在容器内同步执行一个 job，返回可写入 stdout 的响应对象。"""
    if not isinstance(payload, Mapping):
        raise SandboxJobError("job 必须是 JSON 对象")
    if payload.get("protocol") != SANDBOX_JOB_PROTOCOL:
        raise SandboxJobError(f"不支持的 job 协议：{payload.get('protocol')!r}")
    mode = payload.get("mode")
    if mode not in JOB_MODES:
        raise SandboxJobError(f"不支持的 job.mode：{mode!r}")
    out_dir_posix = _validated_out_dir(payload.get("out_dir", DEFAULT_CONTAINER_OUT_DIR))
    out_dir = Path(out_dir_posix)
    base_url = payload.get("base_url")
    if not isinstance(base_url, str) or not base_url.strip():
        raise SandboxJobError("job.base_url 必须是非空字符串")
    env = payload.get("env", "demo")
    if not isinstance(env, str) or not env:
        raise SandboxJobError("job.env 必须是非空字符串")
    options = runner_options_from_dict(payload.get("options"))
    cases = _cases_from_payload(payload.get("cases"))
    out_dir.mkdir(parents=True, exist_ok=True)

    run_result: RunExecutionResult | None = None
    raw_results: list[dict[str, Any]] | None = None
    if mode == "manifest":
        entries = _manifest_entries(payload.get("entries"))
        parallel = _non_negative_int(payload, "parallel", 2)
        if parallel < 1:
            raise SandboxJobError("job.parallel 必须 >= 1")
        case_timeout_s = _positive_float(payload, "case_timeout_s", 120.0)
        max_retries = _non_negative_int(payload, "max_retries", 1)
        flaky_rerun = payload.get("flaky_rerun", True)
        if not isinstance(flaky_rerun, bool):
            raise SandboxJobError("job.flaky_rerun 必须是布尔值")
        rerun_outcomes = payload.get("flaky_rerun_outcomes", ["fail"])
        if not isinstance(rerun_outcomes, list) or not all(isinstance(item, str) for item in rerun_outcomes):
            raise SandboxJobError("job.flaky_rerun_outcomes 必须是字符串数组")
        missing_case_policy = payload.get("missing_case_policy", "raise")
        if missing_case_policy not in ("raise", "record"):
            raise SandboxJobError("job.missing_case_policy 只支持 raise / record")
        run_result = asyncio.run(
            execute_manifest(
                entries,
                cases,
                base_url=base_url,
                out_dir=out_dir,
                env=env,
                options=options,
                parallel=parallel,
                case_timeout_s=case_timeout_s,
                max_retries=max_retries,
                flaky_rerun=flaky_rerun,
                flaky_rerun_outcomes=rerun_outcomes,
                run_id=payload.get("run_id"),
                manifest_id=payload.get("manifest_id"),
                missing_case_policy=missing_case_policy,
            )
        )
    else:
        attempt = payload.get("attempt", 1)
        if isinstance(attempt, bool) or not isinstance(attempt, int) or attempt < 1:
            raise SandboxJobError("job.attempt 必须是正整数")
        raw_results = asyncio.run(
            run_cases(
                cases,
                base_url=base_url,
                out_dir=out_dir,
                env=env,
                options=options,
                attempt=attempt,
                run_id=payload.get("run_id"),
            )
        )

    files = collect_evidence_files(out_dir)
    return {
        "protocol": SANDBOX_JOB_PROTOCOL,
        "mode": mode,
        "out_dir": str(out_dir_posix),
        "run_result": run_result.to_dict() if run_result is not None else None,
        "raw_results": raw_results,
        "files": _encode_files(files),
        "file_count": len(files),
        "total_bytes": sum(len(data) for data in files.values()),
    }


# ------------------------------------------------------------------ job 请求构造


def build_manifest_job_payload(
    *,
    entries: Sequence[Any],
    cases: Sequence[CaseDefinition],
    base_url: str,
    out_dir: str = DEFAULT_CONTAINER_OUT_DIR,
    env: str = "demo",
    options: RunnerOptions | None = None,
    parallel: int = 2,
    case_timeout_s: float = 120.0,
    max_retries: int = 1,
    flaky_rerun: bool = True,
    flaky_rerun_outcomes: Sequence[str] = ("fail",),
    run_id: str | None = None,
    manifest_id: str | None = None,
    missing_case_policy: str = "raise",
) -> dict[str, Any]:
    """构造 run 回归的 manifest job 请求（entries 需可序列化，或带 case_id/case_version）。"""
    serialized_entries: list[dict[str, Any]] = []
    for entry in entries:
        if isinstance(entry, Mapping):
            item = dict(entry)
            serialized_entries.append(
                {
                    "case_id": str(item["case_id"]),
                    "case_version": int(item["case_version"]),
                    **({"priority": str(item["priority"])} if item.get("priority") is not None else {}),
                }
            )
        else:
            item_dict = entry.to_dict() if hasattr(entry, "to_dict") else None
            if isinstance(item_dict, Mapping):
                item = dict(item_dict)
                serialized_entries.append(
                    {
                        "case_id": str(item["case_id"]),
                        "case_version": int(item["case_version"]),
                        **({"priority": str(item["priority"])} if item.get("priority") is not None else {}),
                    }
                )
            else:
                serialized_entries.append(
                    {
                        "case_id": str(entry.case_id),
                        "case_version": int(entry.case_version),
                    }
                )
    return {
        "protocol": SANDBOX_JOB_PROTOCOL,
        "mode": "manifest",
        "entries": serialized_entries,
        "cases": [case.to_dict() for case in cases],
        "base_url": base_url,
        "out_dir": out_dir,
        "env": env,
        "options": runner_options_to_dict(options or RunnerOptions()),
        "parallel": parallel,
        "case_timeout_s": case_timeout_s,
        "max_retries": max_retries,
        "flaky_rerun": flaky_rerun,
        "flaky_rerun_outcomes": list(flaky_rerun_outcomes),
        "run_id": run_id,
        "manifest_id": manifest_id,
        "missing_case_policy": missing_case_policy,
    }


def build_cases_job_payload(
    *,
    cases: Sequence[CaseDefinition],
    base_url: str,
    out_dir: str = DEFAULT_CONTAINER_OUT_DIR,
    env: str = "demo",
    options: RunnerOptions | None = None,
    attempt: int = 1,
    run_id: str | None = None,
) -> dict[str, Any]:
    """构造旧 cases 目录执行的 job 请求（``run_cases`` 模式）。"""
    return {
        "protocol": SANDBOX_JOB_PROTOCOL,
        "mode": "cases",
        "cases": [case.to_dict() for case in cases],
        "base_url": base_url,
        "out_dir": out_dir,
        "env": env,
        "options": runner_options_to_dict(options or RunnerOptions()),
        "attempt": attempt,
        "run_id": run_id,
    }


# ------------------------------------------------------------------ 宿主解析 / 落盘


@dataclass(frozen=True)
class SandboxJobOutput:
    """宿主从容器 stdout 解析出的 job 输出（尚未落盘）。"""

    mode: str
    container_out_dir: str
    run_result: RunExecutionResult | None
    raw_results: tuple[dict[str, Any], ...] | None
    files: Mapping[str, bytes]


@dataclass(frozen=True)
class MaterializedJobOutput:
    """落盘到本地临时 out_dir 后的沙箱输出。"""

    mode: str
    local_root: Path
    files: tuple[str, ...]
    run_result: RunExecutionResult | None
    raw_results: tuple[dict[str, Any], ...] | None


def _decode_files(raw_files: Any) -> dict[str, bytes]:
    if raw_files is None:
        return {}
    if not isinstance(raw_files, Mapping):
        raise SandboxJobError("job 输出 files 必须是对象")
    decoded: dict[str, bytes] = {}
    for raw_rel, raw_data in raw_files.items():
        rel = _safe_relative_path(raw_rel)
        if not isinstance(raw_data, str):
            raise SandboxJobError(f"证据文件 {rel} 的内容不是 base64 字符串")
        try:
            data = base64.b64decode(raw_data.encode("ascii"), validate=True)
        except (UnicodeEncodeError, binascii.Error, ValueError) as exc:
            raise SandboxJobError(f"证据文件 {rel} 的 base64 非法") from exc
        decoded[rel.as_posix()] = data
    return decoded


def parse_job_output(stdout: str) -> SandboxJobOutput:
    """从容器 stdout 提取 job 协议 JSON（容忍前置日志行）。"""
    if not isinstance(stdout, str):
        raise SandboxJobError("job stdout 必须是字符串")
    envelope: Mapping[str, Any] | None = None
    for line in reversed(stdout.splitlines()):
        stripped = line.strip()
        if not stripped.startswith("{"):
            continue
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict) and parsed.get("protocol") == SANDBOX_JOB_PROTOCOL:
            envelope = parsed
            break
    if envelope is None:
        tail = stdout.strip()[-400:]
        raise SandboxJobError(f"沙箱 runner 输出缺少 job 协议 JSON（stdout 末尾：{tail!r}）")
    mode = envelope.get("mode")
    if mode not in JOB_MODES:
        raise SandboxJobError(f"job 输出 mode 非法：{mode!r}")
    container_out_dir = _validated_out_dir(envelope.get("out_dir"))
    files = _decode_files(envelope.get("files"))
    raw_run_result = envelope.get("run_result")
    raw_results = envelope.get("raw_results")
    run_result: RunExecutionResult | None = None
    if raw_run_result is not None:
        try:
            run_result = RunExecutionResult.from_dict(raw_run_result)
        except (TypeError, ValueError) as exc:
            raise SandboxJobError(f"job 输出 run_result 非法：{exc}") from exc
    parsed_raw: tuple[dict[str, Any], ...] | None = None
    if raw_results is not None:
        if not isinstance(raw_results, list) or not all(isinstance(item, Mapping) for item in raw_results):
            raise SandboxJobError("job 输出 raw_results 必须是对象数组")
        parsed_raw = tuple(dict(item) for item in raw_results)
    if mode == "manifest":
        if run_result is None or parsed_raw is not None:
            raise SandboxJobError("manifest job 输出必须包含 run_result 且不含 raw_results")
    else:
        if parsed_raw is None or run_result is not None:
            raise SandboxJobError("cases job 输出必须包含 raw_results 且不含 run_result")
    return SandboxJobOutput(
        mode=mode,
        container_out_dir=str(container_out_dir),
        run_result=run_result,
        raw_results=parsed_raw,
        files=files,
    )


def _map_container_path(raw_path: str, container_root: PurePosixPath, local_root: Path) -> Path:
    if not isinstance(raw_path, str) or not raw_path or "\x00" in raw_path:
        raise SandboxJobError(f"证据目录路径非法：{raw_path!r}")
    path = PurePosixPath(raw_path)
    if not path.is_absolute():
        raise SandboxJobError(f"证据目录必须是绝对路径：{raw_path!r}")
    try:
        rel = path.relative_to(container_root)
    except ValueError as exc:
        raise SandboxJobError(f"证据目录不在容器 out_dir（{container_root}）下：{raw_path!r}") from exc
    if ".." in rel.parts:
        raise SandboxJobError(f"证据目录路径非法：{raw_path!r}")
    return local_root.joinpath(*rel.parts)


def materialize_job_output(output: SandboxJobOutput, local_root: Path) -> MaterializedJobOutput:
    """把容器证据文件安全落到本地临时目录并重映射 ``AttemptResult.evidence_dir``。"""
    root = Path(local_root)
    root.mkdir(parents=True, exist_ok=True)
    base = root.resolve()
    for raw_rel, data in sorted(output.files.items()):
        rel = _safe_relative_path(raw_rel)
        target = root.joinpath(*rel.parts)
        resolved = target.resolve()
        if not resolved.is_relative_to(base):
            raise SandboxJobError(f"证据文件路径逃逸本地 out_dir：{raw_rel!r}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    run_result = output.run_result
    if run_result is not None:
        container_root = PurePosixPath(output.container_out_dir)
        for execution in run_result.case_executions:
            for attempt in execution.attempts:
                if attempt.evidence_dir is None:
                    continue
                attempt.evidence_dir = str(_map_container_path(attempt.evidence_dir, container_root, root))
    return MaterializedJobOutput(
        mode=output.mode,
        local_root=root,
        files=tuple(sorted(output.files)),
        run_result=run_result,
        raw_results=output.raw_results,
    )


# ------------------------------------------------------------------ CLI 入口


def _read_stdin_payload() -> Mapping[str, Any]:
    raw = sys.stdin.buffer.read()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SandboxJobError(f"stdin 不是 UTF-8：{exc}") from exc
    if not text.strip():
        raise SandboxJobError("stdin 为空，未收到 job JSON")
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SandboxJobError(f"stdin 不是合法 JSON：{exc}") from exc
    if not isinstance(payload, Mapping):
        raise SandboxJobError("stdin job 必须是 JSON 对象")
    return payload


def main() -> int:
    try:
        payload = _read_stdin_payload()
        response = run_job_payload(payload)
    except BaseException:  # noqa: BLE001 - 诊断写 stderr，进程以非 0 退出
        traceback.print_exc(file=sys.stderr)
        return 2
    sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "DEFAULT_CONTAINER_OUT_DIR",
    "JOB_MODES",
    "SANDBOX_JOB_PROTOCOL",
    "MaterializedJobOutput",
    "SandboxJobError",
    "SandboxJobOutput",
    "build_cases_job_payload",
    "build_manifest_job_payload",
    "collect_evidence_files",
    "main",
    "materialize_job_output",
    "parse_job_output",
    "run_job_payload",
    "runner_options_from_dict",
    "runner_options_to_dict",
]

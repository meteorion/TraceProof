"""S1 spike：Runner 环境的精确版本核对 + Playwright / browser-use 探针。

验证执行计划 §8.3 S1 成功标准（同一镜像内）：
- Playwright Python 跑通 1 条用例（含 trace / network 证据）——复用 S2 薄 Runner；
- browser-use 执行 1 次有界探索（`max_steps` 上限）——用脚本化 `ScriptedChatModel`
  驱动完整 Agent 循环（不依赖真实模型 Key），验证 0.11.1 的 Agent / BrowserSession /
  动态 ActionModel 接口在 Python 3.12 + Playwright 锁版本下可用。

精确版本由 `backend/pyproject.toml` 的 `runner` 依赖组与 `uv.lock` 锁定；
镜像内直接 `python -m traceproof.spikes.s1_env --base-url http://... --out ...` 自检。
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.metadata
import json
import sys
import typing
from pathlib import Path
from typing import Any

from traceproof.spikes.browser_env import resolve_chromium_executable
from traceproof.spikes.s2_thin_runner import ManifestError, load_manifest, run_shard

PINNED_PLAYWRIGHT = "1.56.0"
PINNED_BROWSER_USE = "0.11.1"
REPO_ROOT = Path(__file__).resolve().parents[3]
S2_MANIFEST = REPO_ROOT / "examples" / "spikes" / "s2_manifest.json"
PLAYWRIGHT_PROBE_CASE = "TC-SPIKE-001"


def installed_versions() -> dict[str, str]:
    """读取当前环境里 runner 关键包的版本（缺失记空串）。"""

    def _version(name: str) -> str:
        try:
            return importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            return ""

    return {"playwright": _version("playwright"), "browser-use": _version("browser-use")}


def version_pins_ok() -> tuple[bool, dict[str, str]]:
    versions = installed_versions()
    ok = versions["playwright"] == PINNED_PLAYWRIGHT and versions["browser-use"] == PINNED_BROWSER_USE
    return ok, versions


def playwright_probe_manifest(base_url: str) -> dict[str, Any]:
    """从 S2 清单里取主路径用例，作为 S1 的 1 条 Playwright 用例。"""
    manifest = load_manifest(S2_MANIFEST)
    cases = [case for case in manifest["cases"] if case["case_id"] == PLAYWRIGHT_PROBE_CASE]
    if not cases:
        raise ManifestError(f"S2 清单缺少探针用例 {PLAYWRIGHT_PROBE_CASE}")
    manifest["cases"] = cases
    manifest["base_url"] = base_url.rstrip("/")
    manifest["run_id"] = "RUN-261226-902"
    return manifest


async def run_playwright_probe(base_url: str, out_dir: Path) -> dict[str, Any]:
    """用锁定版本 Playwright 跑 1 条用例，产出 trace / network / screenshot 证据。"""
    manifest = playwright_probe_manifest(base_url)
    payload = await run_shard(manifest, 0, 1, out_dir)
    case = payload["cases"][0]
    evidence_dir = Path(case["evidence_dir"])
    return {
        "status": case["status"],
        "duration_ms": case["duration_ms"],
        "assertions": case["assertions"],
        "evidence": case["evidence"],
        "result_path": str(out_dir / manifest["run_id"] / "shard-0-of-1" / "raw_result.json"),
        "trace_bytes": (evidence_dir / "trace.zip").stat().st_size
        if (evidence_dir / "trace.zip").is_file()
        else 0,
        "network_requests": len(json.loads((evidence_dir / "network.json").read_text(encoding="utf-8")))
        if (evidence_dir / "network.json").is_file()
        else 0,
    }


class ScriptedChatModel:
    """脚本化假 LLM：第 1 步 navigate 到登录页，第 2 步 done —— 驱动一次确定性的有界探索。"""

    model = "scripted-spike"
    model_name = "scripted-spike"
    provider = "scripted"
    name = "scripted"

    def __init__(self, target_url: str) -> None:
        self.target_url = target_url
        self.calls = 0

    async def ainvoke(self, messages: Any, output_format: Any = None, **kwargs: Any) -> Any:
        from browser_use.llm.views import ChatInvokeCompletion

        if output_format is None:
            raise RuntimeError("ScriptedChatModel 需要 Agent 传入 output_format")
        self.calls += 1
        if self.calls == 1:
            completion = _build_action_output(
                output_format,
                "navigate",
                {"url": self.target_url, "new_tab": False},
                next_goal="打开登录页",
            )
        else:
            completion = _build_action_output(
                output_format,
                "done",
                {"text": f"已打开登录页 {self.target_url}", "success": True, "files_to_display": []},
                next_goal="结束有界探索",
            )
        return ChatInvokeCompletion(completion=completion, usage=None)


def _first_type(annotation: Any) -> type[Any] | None:
    """从 `T | None` / `Union[...]` 注解里取第一个具体类型。"""
    if isinstance(annotation, type):
        return annotation
    return next((arg for arg in typing.get_args(annotation) if isinstance(arg, type)), None)


def _build_action_instance(action_model: Any, action_name: str, params: dict[str, Any]) -> Any:
    """browser-use 0.11 的动态 ActionModel 是 RootModel[Union[单个动作模型]]；单动作时退化为单个模型。"""
    if "root" in action_model.model_fields:
        union_args = typing.get_args(action_model.model_fields["root"].annotation)
        for candidate in union_args:
            field = candidate.model_fields.get(action_name)
            if field is None:
                continue
            param_model = _first_type(field.annotation)
            payload = param_model(**params) if param_model is not None else params
            return action_model(root=candidate(**{action_name: payload}))
    # 只有一个可用动作时直接是包含动作字段的模型
    field = action_model.model_fields.get(action_name)
    if field is None:
        raise RuntimeError(
            f"动作 {action_name!r} 不在动态 ActionModel 中：{sorted(action_model.model_fields)}"
        )
    param_model = _first_type(field.annotation)
    payload = param_model(**params) if param_model is not None else params
    return action_model(**{action_name: payload})


def _build_action_output(
    output_format: Any,
    action_name: str,
    params: dict[str, Any],
    *,
    next_goal: str,
) -> Any:
    """按 browser-use 动态生成的 AgentOutput / ActionModel 构造一次动作输出。"""
    action_annotation = output_format.model_fields["action"].annotation
    action_model = next(
        (arg for arg in typing.get_args(action_annotation) if isinstance(arg, type)),
        None,
    )
    if action_model is None:
        raise RuntimeError(f"无法解析动态 ActionModel：{action_annotation!r}")
    payload: dict[str, Any] = {"action": [_build_action_instance(action_model, action_name, params)]}
    defaults = {
        "thinking": "scripted spike",
        "evaluation_previous_goal": "n/a",
        "memory": "scripted spike",
        "next_goal": next_goal,
    }
    for field_name, value in defaults.items():
        if field_name in output_format.model_fields:
            payload[field_name] = value
    return output_format(**payload)


async def run_browser_use_probe(base_url: str, evidence_dir: Path, *, max_steps: int = 3) -> dict[str, Any]:
    """用 browser-use Agent 做一次有界探索（脚本化 LLM，最多 max_steps 步）。"""
    from browser_use import Agent, BrowserProfile

    evidence_dir.mkdir(parents=True, exist_ok=True)
    target_url = f"{base_url.rstrip('/')}/login"
    executable = resolve_chromium_executable()
    profile_kwargs: dict[str, Any] = {
        "headless": True,
        "user_data_dir": str(evidence_dir / "browser-profile"),
        "keep_alive": False,
        # 探索 Adapter 不需要广告拦截等默认扩展；下载失败会在受限网络下拖慢甚至阻塞启动
        "enable_default_extensions": False,
        # browser-use 默认把下载目录写到硬编码的 /tmp/browser-use-downloads-*（Windows 上是当前盘根），
        # 显式收进证据目录，避免污染盘根并保证沙箱 / 只读根环境下可写
        "downloads_path": str(evidence_dir / "downloads"),
    }
    if executable is not None:
        profile_kwargs["executable_path"] = str(executable)
    profile = BrowserProfile(**profile_kwargs)
    llm = ScriptedChatModel(target_url)
    agent = Agent(
        task=f"打开 {target_url} 并确认登录表单可见后结束探索。",
        llm=llm,  # type: ignore[arg-type] - 脚本化模型满足 BaseChatModel 协议
        browser_profile=profile,
    )
    try:
        history = await asyncio.wait_for(agent.run(max_steps=max_steps), timeout=90)
    finally:
        close = getattr(agent, "close", None)
        if close is not None:
            try:
                await close()
            except Exception:  # noqa: BLE001 - 关闭失败不覆盖主结果
                pass
    result = {
        "max_steps": max_steps,
        "llm_calls": llm.calls,
        "steps": len(history),
        "done": bool(history.is_done()),
        "final_result": history.final_result(),
        "visited_urls": history.urls(),
    }
    (evidence_dir / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    with (evidence_dir / "history.txt").open("w", encoding="utf-8") as fh:
        fh.write(str(history))
    return result


async def run_all(base_url: str, out_dir: Path) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    pins_ok, versions = version_pins_ok()
    playwright_result = await run_playwright_probe(base_url, out_dir)
    browser_use_result = await run_browser_use_probe(base_url, out_dir / "browser-use")
    summary = {
        "versions": versions,
        "pins_ok": pins_ok,
        "playwright_probe": playwright_result,
        "browser_use_probe": browser_use_result,
    }
    (out_dir / "s1_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="traceproof-spike-s1", description="S1 Runner 环境自检")
    parser.add_argument("--base-url", default="http://127.0.0.1:8790", help="demo SUT 地址")
    parser.add_argument("--out", required=True, type=Path, help="证据输出目录")
    args = parser.parse_args(argv)
    try:
        summary = asyncio.run(run_all(args.base_url, args.out))
    except Exception as exc:  # noqa: BLE001 - CLI 给出可读失败信息
        print(f"S1 探针失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    ok = (
        summary["pins_ok"]
        and summary["playwright_probe"]["status"] == "pass"
        and summary["browser_use_probe"]["done"]
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

"""`python -m traceproof_runner`：在 demo SUT 上执行用例，输出 raw_result + 证据目录。"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from traceproof_runner.case import (
    CaseDefinition,
    CaseLoadError,
    iter_case_files,
    load_case_file,
    parse_shard,
    shard_items,
)
from traceproof_runner.runner import RunnerOptions, run_cases


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="traceproof-runner",
        description="TraceProof 薄 Runner：执行 1..n 条用例（声明式 case.json），采集证据到输出目录",
    )
    parser.add_argument("--case", action="append", default=[], help="用例文件（可重复；默认 case.json）")
    parser.add_argument("--cases-dir", type=Path, default=None, help="用例目录（执行其中全部 */case.json）")
    parser.add_argument("--base-url", required=True, help="被测环境地址，如 http://127.0.0.1:8790")
    parser.add_argument("--out", required=True, type=Path, help="结果与证据输出目录")
    parser.add_argument("--env", default="demo", help="环境名（写入 raw_result，默认 demo）")
    parser.add_argument("--attempt", type=int, default=1, help="attempt 序号（默认 1）")
    parser.add_argument("--run-id", default=None, help="关联 Run ID（可选）")
    parser.add_argument("--shard", default="0/1", help="分片 i/n（默认 0/1）")
    parser.add_argument("--timeout-s", type=float, default=120.0, help="单用例默认墙钟超时（秒）")
    parser.add_argument("--no-network-capture", action="store_true", help="关闭 Network 抓包（V1 缺证场景）")
    parser.add_argument("--no-trace", action="store_true", help="不录 Playwright trace")
    parser.add_argument("--no-console", action="store_true", help="不采 Console")
    parser.add_argument("--no-screenshot", action="store_true", help="不截图")
    parser.add_argument("--no-dom", action="store_true", help="不采 DOM 快照")
    parser.add_argument("--headful", action="store_true", help="有头模式（默认 headless）")
    return parser


def _load_cases(args: argparse.Namespace) -> list[CaseDefinition]:
    files: list[Path] = []
    if args.cases_dir is not None:
        files.extend(iter_case_files(args.cases_dir))
    for item in args.case:
        path = Path(item)
        if path.is_dir():
            files.extend(iter_case_files(path))
        else:
            files.append(path)
    if not files:
        raise CaseLoadError("未指定用例：用 --case <case.json> 或 --cases-dir <dir>")
    return [load_case_file(path) for path in files]


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.attempt < 1:
        print("参数错误：--attempt 必须 ≥ 1", file=sys.stderr)
        return 2
    try:
        index, total = parse_shard(args.shard)
        cases = _load_cases(args)
        selected = shard_items(cases, index, total)
    except CaseLoadError as exc:
        print(f"参数错误：{exc}", file=sys.stderr)
        return 2
    overrides: dict[str, bool] = {}
    if args.no_network_capture:
        overrides["network"] = False
    if args.no_trace:
        overrides["trace"] = False
    if args.no_console:
        overrides["console"] = False
    if args.no_screenshot:
        overrides["screenshot"] = False
    if args.no_dom:
        overrides["dom"] = False
    options = RunnerOptions(
        headless=not args.headful,
        default_timeout_s=max(0.1, float(args.timeout_s)),
        capture_overrides=overrides,
    )
    results = asyncio.run(
        run_cases(
            selected,
            base_url=args.base_url,
            out_dir=args.out,
            env=args.env,
            options=options,
            attempt=args.attempt,
            run_id=args.run_id,
        )
    )
    counts: dict[str, int] = {"completed": 0, "error": 0, "blocked": 0}
    summary_items: list[dict[str, Any]] = []
    for case, result in zip(selected, results, strict=True):
        counts[result["status"]] = counts.get(result["status"], 0) + 1
        case_dir = args.out / case.case_id
        summary_items.append(
            {
                "case_id": case.case_id,
                "case_version": case.case_version,
                "status": result["status"],
                "error": result["error"],
                "evidence_dir": str(case_dir),
                "raw_result": str(case_dir / "raw_result.json"),
                "evidence_files": result.get("evidence_files", {}),
            }
        )
    payload = {
        "runner_contract": "traceproof_runner.v0",
        "shard": {"index": index, "total": total},
        "selected": len(selected),
        "counts": counts,
        "cases": summary_items,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if counts.get("completed", 0) == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())

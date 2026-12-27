#!/usr/bin/env python3
# ruff: noqa: E501
"""TraceProof 备份：SQLite 在线备份 + 证据 + cases-repo + 可选 config。

只依赖 Python 标准库。SQLite 使用在线 backup API，运行中的后端也可安全备份；
不会修改源数据库。输出为自描述 tar.gz（含 manifest.json 与每个文件的 SHA-256）。

默认路径与标准本地部署一致（backend/data/...）；也可通过环境变量覆盖：
TRACEPROOF_STORAGE__DB_PATH / TRACEPROOF_EVIDENCE__ROOT / TRACEPROOF_CASES_REPO / TRACEPROOF_CONFIG。
容器内同样适用（compose 已设置这些变量）。

用法：
    uv run --directory backend python ../scripts/backup.py
    uv run --directory backend python ../scripts/backup.py --out ../backups/tp.tar.gz
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tarfile
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]


def _say(message: str) -> None:
    print(f"[backup] {message}", flush=True)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _resolve(value: str | None, *, default: Path, cwd: Path) -> Path:
    if not value:
        return default.resolve()
    path = Path(value)
    return (path if path.is_absolute() else cwd / path).resolve()


def _sqlite_snapshot(db: Path, snapshot: Path) -> dict[str, Any]:
    src = sqlite3.connect(str(db), timeout=30)
    try:
        src.execute("PRAGMA query_only = ON")
        dst = sqlite3.connect(str(snapshot))
        try:
            src.backup(dst)
            # 把快照转成单文件（DELETE 日志模式），恢复时不依赖 -wal/-shm。
            dst.execute("PRAGMA journal_mode = DELETE")
            dst.commit()
        finally:
            dst.close()
    finally:
        src.close()
    check = sqlite3.connect(f"file:{snapshot.as_posix()}?mode=ro", uri=True)
    try:
        integrity = check.execute("PRAGMA integrity_check").fetchone()[0]
        page_count = check.execute("PRAGMA page_count").fetchone()[0]
    finally:
        check.close()
    if integrity != "ok":
        raise RuntimeError(f"SQLite 快照完整性检查失败：{integrity}")
    return {"integrity_check": integrity, "page_count": page_count}


def _copy_tree(source: Path, target: Path, warnings: list[str], label: str) -> bool:
    if not source.exists():
        warnings.append(f"{label} 不存在，已跳过：{source}")
        return False
    if not source.is_dir():
        warnings.append(f"{label} 不是目录，已跳过：{source}")
        return False
    shutil.copytree(source, target, symlinks=False, dirs_exist_ok=True)
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="TraceProof 备份（SQLite + 证据 + cases-repo + config）")
    parser.add_argument("--repo", default=str(REPO), help="仓库根目录")
    parser.add_argument("--db", help="SQLite 数据库路径")
    parser.add_argument("--evidence", help="证据目录")
    parser.add_argument("--cases-repo", help="cases-repo 目录")
    parser.add_argument("--config", help="config.toml 路径")
    parser.add_argument("--no-config", action="store_true", help="不备份 config.toml")
    parser.add_argument("--out", help="输出 tar.gz（默认 backups/traceproof-backup-<UTC时间>.tar.gz）")
    args = parser.parse_args(argv)
    started = time.perf_counter()
    repo = Path(args.repo).resolve()
    cwd = Path.cwd()
    env = os.environ
    db = Path(args.db).resolve() if args.db else _resolve(env.get("TRACEPROOF_STORAGE__DB_PATH"), default=repo / "backend" / "data" / "traceproof.db", cwd=cwd)
    evidence = Path(args.evidence).resolve() if args.evidence else _resolve(env.get("TRACEPROOF_EVIDENCE__ROOT"), default=repo / "backend" / "data" / "evidence", cwd=cwd)
    cases_repo = Path(args.cases_repo).resolve() if args.cases_repo else _resolve(env.get("TRACEPROOF_CASES_REPO"), default=repo / "examples" / "cases-repo", cwd=cwd)
    config = Path(args.config).resolve() if args.config else _resolve(env.get("TRACEPROOF_CONFIG"), default=repo / "config.toml", cwd=cwd)
    now = datetime.now(UTC)
    out = Path(args.out).resolve() if args.out else repo / "backups" / f"traceproof-backup-{now.strftime('%Y%m%d-%H%M%S')}.tar.gz"

    if not db.is_file():
        _say(f"数据库不存在：{db}")
        return 2
    if args.no_config:
        config = None
    elif not config.is_file():
        if args.config or env.get("TRACEPROOF_CONFIG"):
            _say(f"配置文件不存在：{config}")
            return 2
        _say(f"默认配置不存在，跳过：{config}")
        config = None

    warnings: list[str] = []
    with tempfile.TemporaryDirectory(prefix="traceproof-backup-") as tmp_name:
        staging = Path(tmp_name)
        (staging / "data").mkdir(parents=True)
        snapshot = staging / "data" / "traceproof.db"
        _say(f"在线备份 SQLite：{db}")
        db_info = _sqlite_snapshot(db, snapshot)
        evidence_copied = _copy_tree(evidence, staging / "data" / "evidence", warnings, "证据目录")
        cases_copied = _copy_tree(cases_repo, staging / "cases-repo", warnings, "cases-repo")
        config_copied = False
        if config is not None:
            shutil.copy2(config, staging / "config.toml")
            config_copied = True

        files: list[dict[str, Any]] = []
        for path in sorted(staging.rglob("*")):
            if path.is_file():
                rel = path.relative_to(staging).as_posix()
                files.append({"path": rel, "size": path.stat().st_size, "sha256": sha256_file(path)})
        manifest = {
            "format": 1,
            "tool": "traceproof-backup",
            "created_at": now.isoformat(),
            "sources": {
                "repo": str(repo),
                "db": str(db),
                "evidence": str(evidence),
                "cases_repo": str(cases_repo),
                "config": str(config) if config_copied and config is not None else None,
            },
            "components": {
                "db": {
                    "archive_path": "data/traceproof.db",
                    "source": str(db),
                    "sha256": sha256_file(snapshot),
                    "size": snapshot.stat().st_size,
                    **db_info,
                },
                "evidence_copied": evidence_copied,
                "cases_repo_copied": cases_copied,
                "config_copied": config_copied,
            },
            "file_count": len(files),
            "total_bytes": sum(item["size"] for item in files),
            "files": files,
            "warnings": warnings,
        }
        manifest_path = staging / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        out.parent.mkdir(parents=True, exist_ok=True)
        _say(f"写入归档：{out}")
        with tarfile.open(out, "w:gz") as archive:
            # 先 manifest，再按排序后的相对路径写入。
            entries = [manifest_path, *sorted(p for p in staging.rglob("*") if p.is_file() and p != manifest_path)]
            for path in entries:
                archive.add(path, arcname=path.relative_to(staging).as_posix(), recursive=False)

    for warning in warnings:
        _say(f"警告：{warning}")
    db_info = manifest["components"]["db"]
    _say(
        f"完成：{manifest['file_count']} 个文件，{manifest['total_bytes']} 字节；"
        f"DB 完整性={db_info['integrity_check']}，页数={db_info['page_count']}；"
        f"归档大小={out.stat().st_size} 字节；用时 {time.perf_counter() - started:.2f}s"
    )
    _say(f"归档 SHA-256：{sha256_file(out)}")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())

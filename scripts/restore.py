#!/usr/bin/env python3
# ruff: noqa: E501
"""TraceProof 恢复：校验并解包 backup.py 生成的 tar.gz 到全新目录。

安全约束：
- 只接受普通文件/目录成员，拒绝绝对路径、`..`、链接和设备文件；
- 只接受白名单路径（data/traceproof.db、data/evidence/**、cases-repo/**、config.toml、manifest.json）；
- 按 manifest.json 逐文件校验 SHA-256 / 大小，并重新对恢复出的 SQLite 做 integrity_check；
- 默认恢复到新目录；目标非空时未加 --force 直接拒绝。

用法：
    uv run --directory backend python ../scripts/restore.py --archive ../backups/tp.tar.gz --dest ../restore-dir
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import sys
import tarfile
import tempfile
import time
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]


def _say(message: str) -> None:
    print(f"[restore] {message}", flush=True)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _default_dest(archive: Path) -> Path:
    name = archive.name
    for suffix in (".tar.gz", ".tgz", ".tar"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
            break
    return archive.parent / f"{name}-restored"


def _allowed(name: str) -> bool:
    return (
        name in {"manifest.json", "config.toml", "data/traceproof.db"}
        or name.startswith("data/evidence/")
        or name.startswith("cases-repo/")
    )


def _unsafe_member(member: tarfile.TarInfo) -> bool:
    name = member.name.replace("\\", "/")
    if not name or name.startswith("/") or name.startswith("./"):
        return True
    parts = name.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return True
    if ":" in parts[0]:
        return True
    if not (member.isfile() or member.isdir()):
        return True
    if member.issym() or member.islnk() or member.isdev():
        return True
    return not _allowed(name) and not any(name.rstrip("/") == prefix.rstrip("/") for prefix in ("data", "data/evidence", "cases-repo"))


def _extract_safely(archive: Path, staging: Path) -> None:
    with tarfile.open(archive, "r:gz") as tar:
        for member in tar.getmembers():
            name = member.name.replace("\\", "/").rstrip("/")
            if not name:
                continue
            if _unsafe_member(member):
                raise ValueError(f"归档包含不接受的成员：{member.name!r}")
            target = (staging / name).resolve()
            if staging.resolve() not in target.parents and target != staging.resolve():
                raise ValueError(f"成员路径逃出解包目录：{member.name!r}")
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            source = tar.extractfile(member)
            if source is None:
                raise ValueError(f"无法读取成员：{member.name!r}")
            with source, target.open("wb") as handle:
                shutil.copyfileobj(source, handle)


def _verify(staging: Path) -> dict[str, Any]:
    manifest_path = staging / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError("归档缺少 manifest.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("format") != 1 or manifest.get("tool") != "traceproof-backup":
        raise ValueError("不支持的备份格式")
    listed: dict[str, dict[str, Any]] = {}
    for entry in manifest.get("files", []):
        listed[entry["path"]] = entry
    actual = {p.relative_to(staging).as_posix() for p in staging.rglob("*") if p.is_file() and p.name != "manifest.json"}
    if actual != set(listed):
        missing = sorted(set(listed) - actual)
        extra = sorted(actual - set(listed))
        raise ValueError(f"文件清单不一致：缺少={missing[:5]} 多出={extra[:5]}")
    for rel, entry in listed.items():
        path = staging / rel
        if path.stat().st_size != entry["size"] or sha256_file(path) != entry["sha256"]:
            raise ValueError(f"文件校验失败：{rel}")
    db_path = staging / "data" / "traceproof.db"
    if not db_path.is_file():
        raise ValueError("归档缺少 data/traceproof.db")
    db_expected = manifest["components"]["db"]["sha256"]
    if sha256_file(db_path) != db_expected:
        raise ValueError("SQLite 主文件 SHA-256 与 manifest 不一致")
    check = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        integrity = check.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        check.close()
    if integrity != "ok":
        raise ValueError(f"恢复后的 SQLite 完整性检查失败：{integrity}")
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="TraceProof 恢复（校验 + 解包）")
    parser.add_argument("--archive", required=True, help="backup.py 生成的 tar.gz")
    parser.add_argument("--dest", help="恢复目标目录（默认 <归档名>-restored）")
    parser.add_argument("--force", action="store_true", help="目标目录已存在且非空时先清空")
    args = parser.parse_args(argv)
    started = time.perf_counter()
    archive = Path(args.archive).resolve()
    if not archive.is_file():
        _say(f"归档不存在：{archive}")
        return 2
    dest = Path(args.dest).resolve() if args.dest else _default_dest(archive).resolve()
    protected = {Path(dest.anchor), Path.home().resolve(), REPO.resolve()}
    if dest in protected:
        _say(f"拒绝恢复到受保护目录：{dest}")
        return 2
    if dest.exists() and not dest.is_dir():
        _say(f"目标已存在且不是目录：{dest}")
        return 2
    if dest.is_dir() and any(dest.iterdir()) and not args.force:
        _say(f"目标目录非空：{dest}（使用 --force 清空后恢复）")
        return 3

    with tempfile.TemporaryDirectory(prefix="traceproof-restore-") as tmp_name:
        staging = Path(tmp_name)
        try:
            _extract_safely(archive, staging)
            manifest = _verify(staging)
        except (ValueError, OSError, tarfile.TarError, json.JSONDecodeError) as exc:
            _say(f"恢复中止：{exc}")
            return 4
        # 只有归档通过全部校验后才允许 --force 清空已有目标，避免坏归档先删数据。
        if dest.is_dir() and any(dest.iterdir()):
            _say(f"--force：清空目标目录 {dest}")
            for child in dest.iterdir():
                if child.is_dir() and not child.is_symlink():
                    shutil.rmtree(child)
                else:
                    child.unlink()
        dest.mkdir(parents=True, exist_ok=True)
        for child in staging.iterdir():
            source = child
            target = dest / child.name
            if source.is_dir():
                shutil.copytree(source, target, symlinks=False, dirs_exist_ok=True)
            else:
                shutil.copy2(source, target)
        manifest = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))

    _say(f"恢复完成：{dest}（{manifest['file_count']} 个文件，源备份时间 {manifest['created_at']}）")
    _say(f"耗时 {time.perf_counter() - started:.2f}s")
    comps = manifest["components"]
    if comps.get("config_copied"):
        _say(f"已恢复 config：{dest / 'config.toml'}")
    _say("用以下隔离参数启动（示例，按需调整端口/是否启动 demo SUT）：")
    _say(
        "  uv run --directory backend python ../scripts/start_local.py "
        f"--config \"{dest / 'config.toml'}\" --db \"{dest / 'data' / 'traceproof.db'}\" "
        f"--evidence-root \"{dest / 'data' / 'evidence'}\" --cases-repo \"{dest / 'cases-repo'}\" "
        "--port 18765 --demo-port 18790"
    )
    _say("或直接设置环境变量 TRACEPROOF_STORAGE__DB_PATH / TRACEPROOF_EVIDENCE__ROOT / TRACEPROOF_CASES_REPO。")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())

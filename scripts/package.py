#!/usr/bin/env python3
# ruff: noqa: E501
"""TraceProof 可分发打包：构建 web/dist 并输出确定性 zip + manifest + sha256。

- 收集 git 跟踪 + 未忽略的新增文件（不含 .git、虚拟环境、node_modules、数据/备份、缓存），
  再额外带上刚构建的 web/dist；
- zip 内每个条目固定时间戳 2020-01-01 00:00:00、排序写入、权限 0644，因此同一提交
  内容重复打包得到相同字节（manifest 不含时间戳）；
- zip 内含 PACKAGE-MANIFEST.json（提交号、文件清单与 SHA-256）；旁边写 .sha256。

用法：
    uv run --directory backend python ../scripts/package.py
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
EXCLUDED_PREFIXES = (
    ".git/",
    ".venv/",
    "backend/.venv/",
    "node_modules/",
    "web/node_modules/",
    "__pycache__/",
    "backend/.pytest_cache/",
    "backend/.ruff_cache/",
    ".pytest_cache/",
    ".ruff_cache/",
    ".workbuddy/",
    ".screenshots/",
    "data/",
    "backend/data/",
    "backups/",
    "release/",
    "dist-packages/",
    "web/dist/",
)
EXCLUDED_NAMES = {".DS_Store", "Thumbs.db"}


def _say(message: str) -> None:
    print(f"[package] {message}", flush=True)


def _git(repo: Path, args: list[str]) -> bytes:
    return subprocess.run(["git", *args], cwd=str(repo), check=True, stdout=subprocess.PIPE).stdout


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _excluded(relative: str) -> bool:
    return relative.endswith(".pyc") or relative in EXCLUDED_NAMES or any(relative.startswith(p) for p in EXCLUDED_PREFIXES)


def _collect(repo: Path) -> list[str]:
    tracked = _git(repo, ["ls-files", "-z"]).decode("utf-8").split("\0")
    untracked = _git(repo, ["ls-files", "-z", "--others", "--exclude-standard"]).decode("utf-8").split("\0")
    names = {name for name in (*tracked, *untracked) if name and not _excluded(name) and (repo / name).is_file()}
    dist = repo / "web" / "dist"
    if not (dist / "index.html").is_file():
        raise SystemExit("[package] web/dist/index.html 不存在；请先构建前端或去掉 --skip-build")
    for path in sorted(dist.rglob("*")):
        if path.is_file():
            names.add(path.relative_to(repo).as_posix())
    return sorted(names)


def _write_entry(archive: zipfile.ZipFile, name: str, data: bytes) -> None:
    info = zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 3
    info.external_attr = 0o644 << 16
    archive.writestr(info, data, compresslevel=9)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="TraceProof 确定性打包")
    parser.add_argument("--repo", default=str(REPO), help="仓库根目录")
    parser.add_argument("--out", help="输出 zip 路径（默认 release/traceproof-<commit>.zip）")
    parser.add_argument("--skip-build", action="store_true", help="跳过 pnpm build（需已有 web/dist）")
    args = parser.parse_args(argv)
    started = time.perf_counter()
    repo = Path(args.repo).resolve()
    pnpm = shutil.which("pnpm") or shutil.which("pnpm.cmd")
    if not args.skip_build:
        if not pnpm:
            raise SystemExit("[package] 未找到 pnpm")
        _say("构建前端：pnpm --dir web build")
        subprocess.run([pnpm, "--dir", str(repo / "web"), "build"], cwd=str(repo), check=True)
    commit = _git(repo, ["rev-parse", "HEAD"]).decode("utf-8").strip()
    dirty = bool(_git(repo, ["status", "--porcelain"]).strip())
    files = _collect(repo)
    out = Path(args.out).resolve() if args.out else repo / "release" / f"traceproof-{commit[:12]}.zip"
    out.parent.mkdir(parents=True, exist_ok=True)

    file_hashes: dict[str, str] = {}
    contents: list[tuple[str, bytes]] = []
    for name in files:
        data = (repo / name).read_bytes()
        file_hashes[name] = hashlib.sha256(data).hexdigest()
        contents.append((name, data))
    manifest = {
        "format": 1,
        "name": "traceproof",
        "version": "0.1.0",
        "commit": commit,
        "dirty": dirty,
        "requires": {"python": ">=3.12,<3.13", "node": "22", "pnpm": "9.14.4"},
        "entrypoints": [
            "scripts/install.sh",
            "scripts/install.ps1",
            "scripts/setup.py",
            "scripts/start.sh",
            "scripts/start.ps1",
            "scripts/start_local.py",
            "scripts/backup.py",
            "scripts/restore.py",
            "docker/control.Dockerfile",
            "docker/compose.yaml",
        ],
        "file_count": len(files),
        "files": file_hashes,
    }
    manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=False) + "\n").encode("utf-8")
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        _write_entry(archive, "PACKAGE-MANIFEST.json", manifest_bytes)
        for name, data in contents:
            _write_entry(archive, name, data)
    digest = _sha256(out)
    checksum_path = out.with_name(out.name + ".sha256")
    checksum_path.write_text(f"{digest}  {out.name}\n", encoding="utf-8")
    _say(f"完成：{out}")
    _say(f"文件数={len(files)}，归档大小={out.stat().st_size} 字节，SHA-256={digest}")
    _say(f"校验文件：{checksum_path}；用时 {time.perf_counter() - started:.2f}s")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())

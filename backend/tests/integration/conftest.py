"""集成测试共享夹具。"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
DEMO_SUT_ENTRY = REPO_ROOT / "examples" / "demo-sut" / "server.py"

# 集成测试的子进程统一按 UTF-8 输出，避免 Windows 上管道默认用 cp936 导致中文断言乱码。
os.environ["PYTHONUTF8"] = "1"
os.environ["PYTHONIOENCODING"] = "utf-8"


@contextmanager
def run_demo_sut() -> Iterator[str]:
    """启动 demo SUT（随机端口），yield 其 base_url。"""
    proc = subprocess.Popen(
        [sys.executable, str(DEMO_SUT_ENTRY), "--port", "0"],
        cwd=REPO_ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.stdout is not None
    line = proc.stdout.readline()
    match = re.search(r"listening on (http://\S+)", line)
    if not match:
        proc.terminate()
        _, err = proc.communicate(timeout=10)
        pytest.fail(f"demo SUT 启动失败: stdout={line!r} stderr={err!r}")
    try:
        yield match.group(1)
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                stream.close()


@pytest.fixture(scope="module")
def demo_sut_url() -> Iterator[str]:
    with run_demo_sut() as url:
        yield url

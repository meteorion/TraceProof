"""MS5 Wave 5.1（G5-1 / V8）：真实 Docker 沙箱集成测试。

不使用 mock：真实构建/复用 ``traceproof-runner:local`` 镜像，真实启动每任务容器、
白名单代理容器与隔离网络，并验证 V8 负向：
- 非白名单域名（即使上游真实可达）经代理返回 403；
- 容器默认无直连外网通路；
- 宿主临时探针文件/宿主环境变量/密钥不可见；无 docker.sock；非 root；根只读；/tmp 可写；
- 非 demo 目标在 ``allow_real_env=false`` 时被拒绝；
- 任务超时后容器被强制删除，``docker ps -a`` 无残留。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from traceproof.config import load_config
from traceproof.runners.sandbox import (
    SandboxPolicyError,
    SandboxRequest,
    SandboxResult,
    SandboxRunner,
    SandboxSpec,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
DEMO_SUT_ENTRY = REPO_ROOT / "examples" / "demo-sut" / "server.py"
IMAGE_TAG = "traceproof-runner:local"


def _docker(*args: str, timeout_s: float = 60.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
        check=False,
    )


def _docker_ready() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        completed = _docker("version", "--format", "{{.Server.Version}}", timeout_s=10.0)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return completed.returncode == 0


@pytest.fixture(scope="module", autouse=True)
def _require_docker() -> None:
    """Docker 不可用时明确失败，绝不静默 skip；本文件是真实 Docker 集成测试，不使用 mock。"""
    if not _docker_ready():
        pytest.fail(
            "需要可用的 Docker 引擎（本文件是真实 Docker 集成测试，不使用 mock，也不允许 skip）；"
            "请先启动 Docker 后再运行。"
        )


def _docker_lines(*args: str) -> list[str]:
    completed = _docker(*args)
    assert completed.returncode == 0, f"docker {' '.join(args)} 失败：{completed.stderr}"
    return [line.strip() for line in completed.stdout.splitlines() if line.strip()]


def _assert_no_residue(result: SandboxResult) -> None:
    """V8：任务容器、代理容器与两个临时网络都不应残留。"""
    containers = set(_docker_lines("ps", "-a", "--format", "{{.Names}}"))
    assert result.container_name not in containers
    assert f"{result.container_name}-proxy" not in containers
    by_label = _docker_lines(
        "ps",
        "-a",
        "--filter",
        f"label=traceproof.sandbox.id={result.sandbox_id}",
        "--format",
        "{{.Names}}",
    )
    assert by_label == []
    networks = set(_docker_lines("network", "ls", "--format", "{{.Name}}"))
    assert f"{result.container_name}-int" not in networks
    assert f"{result.container_name}-eg" not in networks
    network_labels = _docker_lines(
        "network",
        "ls",
        "--filter",
        f"label=traceproof.sandbox.id={result.sandbox_id}",
        "--format",
        "{{.Name}}",
    )
    assert network_labels == []


@pytest.fixture(scope="module")
def demo_sut_public() -> Iterator[int]:
    """在宿主 0.0.0.0 上随机端口启动 demo SUT，供容器经代理访问。"""
    proc = subprocess.Popen(
        [sys.executable, str(DEMO_SUT_ENTRY), "--host", "0.0.0.0", "--port", "0"],
        cwd=REPO_ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.stdout is not None
    try:
        line = proc.stdout.readline()
        match = re.search(r"http://[^:]+:(\d+)", line)
        if not match:
            proc.terminate()
            _, err = proc.communicate(timeout=10)
            pytest.fail(f"demo SUT 启动失败：stdout={line!r} stderr={err!r}")
        port = int(match.group(1))
        deadline = time.monotonic() + 10.0
        while True:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as resp:
                    if resp.status == 200:
                        break
            except OSError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
        yield port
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
def sandbox(demo_sut_public: int) -> SimpleNamespace:
    inspect = _docker("image", "inspect", "--format", "{{.Id}}", IMAGE_TAG, timeout_s=30.0)
    if inspect.returncode != 0:
        pytest.fail(
            f"缺少沙箱镜像 {IMAGE_TAG}；请先执行 "
            f"docker build -f docker/runner.Dockerfile -t {IMAGE_TAG} .；"
            f"详情：{inspect.stderr.strip()}"
        )
    config = load_config()
    spec = replace(
        SandboxSpec.from_config(config),
        demo_base_url=f"http://127.0.0.1:{demo_sut_public}",
    )
    assert spec.allow_real_env is False
    assert spec.effective_allowlist() == ("demo-sut",)
    return SimpleNamespace(
        spec=spec,
        runner=SandboxRunner(spec),
        port=demo_sut_public,
        image_digest=inspect.stdout.strip(),
    )


def test_demo_sut_reachable_via_allowlist_proxy(sandbox: SimpleNamespace) -> None:
    port = sandbox.port
    script = (
        "import json, os, urllib.request; "
        "url=os.environ['TRACEPROOF_TARGET_URL']; "
        "body=urllib.request.urlopen(url, timeout=20).read().decode(); "
        "print(json.dumps({'url': url, 'body': json.loads(body)}))"
    )
    result = sandbox.runner.run(
        SandboxRequest(
            command=("python", "-c", script),
            task_id="demo-health",
            target_url=f"http://127.0.0.1:{port}/api/health",
            timeout_s=30.0,
        )
    )
    assert result.exit_code == 0, result.stderr
    assert result.timed_out is False
    assert result.allowed_hosts == ("demo-sut",)
    assert result.target_url == f"http://demo-sut:{port}/api/health"
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert payload["url"] == f"http://demo-sut:{port}/api/health"
    assert payload["body"]["status"] == "ok"
    assert payload["body"]["service"] == "demo-sut"
    assert result.image == IMAGE_TAG
    assert result.digest == sandbox.image_digest
    assert re.fullmatch(r"[0-9a-f]{64}", result.container_id)
    _assert_no_residue(result)


def test_non_allowlisted_target_blocked_even_when_upstream_reachable(
    sandbox: SimpleNamespace,
) -> None:
    port = sandbox.port
    spec = sandbox.spec
    runner = SandboxRunner(
        spec,
        host_map={
            "demo-sut": f"host.docker.internal:{port}",
            "blocked.test": f"host.docker.internal:{port}",
        },
    )
    script = (
        "import json, urllib.error, urllib.request\n"
        f"url = 'http://blocked.test:{port}/api/health'\n"
        "try:\n"
        "    with urllib.request.urlopen(url, timeout=20) as resp:\n"
        "        out = {'status': resp.status, 'body': resp.read().decode()}\n"
        "except urllib.error.HTTPError as exc:\n"
        "    out = {'status': exc.code, 'body': exc.read().decode()}\n"
        "print(json.dumps(out))\n"
    )
    result = runner.run(
        SandboxRequest(
            command=("python", "-c", script),
            task_id="blocked-domain",
            timeout_s=30.0,
        )
    )
    assert result.exit_code == 0, result.stderr
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert payload["status"] == 403
    assert "blocked by sandbox egress allowlist" in payload["body"]
    assert "status" not in payload["body"]
    assert result.allowed_hosts == ("demo-sut",)
    _assert_no_residue(result)


def test_default_network_has_no_direct_egress(sandbox: SimpleNamespace) -> None:
    script = (
        "import json, socket\n"
        "try:\n"
        "    socket.create_connection(('1.1.1.1', 443), timeout=3).close()\n"
        "    out = 'OPEN'\n"
        "except OSError as exc:\n"
        "    out = 'BLOCKED:' + type(exc).__name__\n"
        "print(json.dumps({'direct': out}))\n"
    )
    result = sandbox.runner.run(
        SandboxRequest(
            command=("python", "-c", script),
            task_id="direct-egress",
            timeout_s=20.0,
        )
    )
    assert result.exit_code == 0, result.stderr
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert payload["direct"].startswith("BLOCKED:"), payload
    _assert_no_residue(result)


def test_allow_real_env_switch_governs_non_demo_targets(sandbox: SimpleNamespace) -> None:
    port = sandbox.port
    with pytest.raises(SandboxPolicyError, match="只允许 demo SUT"):
        sandbox.runner.run(
            SandboxRequest(
                command=("echo", "must-not-run"),
                target_url=f"http://svc.test:{port}/api/health",
            )
        )
    assert sandbox.spec.allow_real_env is False

    real_spec = replace(
        sandbox.spec,
        allow_real_env=True,
        egress_allowlist=("svc.test",),
    )
    real_runner = SandboxRunner(real_spec, host_map={"svc.test": f"host.docker.internal:{port}"})
    script = (
        "import json, os, urllib.request; "
        "url=os.environ['TRACEPROOF_TARGET_URL']; "
        "body=urllib.request.urlopen(url, timeout=20).read().decode(); "
        "print(json.dumps({'url': url, 'status': json.loads(body)['status']}))"
    )
    result = real_runner.run(
        SandboxRequest(
            command=("python", "-c", script),
            task_id="real-env-allowed",
            target_url=f"http://svc.test:{port}/api/health",
            timeout_s=30.0,
        )
    )
    assert result.exit_code == 0, result.stderr
    assert result.allowed_hosts == ("svc.test",)
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert payload == {"url": f"http://svc.test:{port}/api/health", "status": "ok"}
    _assert_no_residue(result)

    with pytest.raises(SandboxPolicyError, match="不在沙箱出网白名单"):
        real_runner.run(
            SandboxRequest(
                command=("echo", "must-not-run"),
                target_url=f"http://other.test:{port}/api/health",
            )
        )


def test_container_isolation_host_secret_readonly_nonroot_and_no_docker_sock(
    sandbox: SimpleNamespace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    probe_dir = tmp_path / f"traceproof-host-probe-{uuid4().hex[:10]}"
    probe_dir.mkdir()
    probe_file = probe_dir / "secret.txt"
    secret_content = f"HOST-PROBE-SECRET-{uuid4().hex}"
    probe_file.write_text(secret_content, encoding="utf-8")
    host_secret = f"ENV-SECRET-{uuid4().hex}"
    control_secret = f"CONTROL-SECRET-{uuid4().hex}"
    monkeypatch.setenv("TRACEPROOF_HOST_SECRET", host_secret)
    monkeypatch.setenv("CONTROL_ONLY_SECRET", control_secret)

    script = f"""
import json, os

out = {{}}
out["uid"] = os.getuid()
out["gid"] = os.getgid()
out["euid"] = os.geteuid()
out["host_secret"] = os.environ.get("TRACEPROOF_HOST_SECRET")
out["control_secret"] = os.environ.get("CONTROL_ONLY_SECRET")
out["explicit"] = os.environ.get("EXPLICIT_OK")
out["home"] = os.environ.get("HOME")
out["proxy"] = os.environ.get("HTTP_PROXY")

try:
    with open({str(probe_file)!r}, "r", encoding="utf-8") as fh:
        out["host_file"] = fh.read()
except OSError as exc:
    out["host_file"] = type(exc).__name__

out["docker_sock"] = os.path.exists("/var/run/docker.sock") or os.path.exists("/run/docker.sock")

try:
    with open("/traceproof-root-write-probe", "w", encoding="utf-8") as fh:
        fh.write("must not be writable")
    out["root_write"] = "WROTE"
except OSError as exc:
    out["root_write"] = type(exc).__name__

try:
    with open("/tmp/traceproof-tmp-probe", "w", encoding="utf-8") as fh:
        fh.write("tmp-ok")
    with open("/tmp/traceproof-tmp-probe", "r", encoding="utf-8") as fh:
        out["tmp_write"] = fh.read()
    os.unlink("/tmp/traceproof-tmp-probe")
except OSError as exc:
    out["tmp_write"] = "ERR:" + type(exc).__name__

root_opts = ""
with open("/proc/mounts", "r", encoding="utf-8") as fh:
    for line in fh:
        fields = line.split()
        if len(fields) >= 4 and fields[1] == "/":
            root_opts = fields[3]
out["root_opts"] = root_opts

with open("/proc/self/mountinfo", "r", encoding="utf-8") as fh:
    mountinfo = fh.read()
with open("/proc/self/status", "r", encoding="utf-8") as fh:
    status = fh.read()
out["mount_leak"] = {probe_dir.name!r} in mountinfo
out["docker_sock_mount"] = "docker.sock" in mountinfo
out["cap_eff"] = next(
    (line.split(":", 1)[1].strip() for line in status.splitlines() if line.startswith("CapEff:")),
    "",
)
out["no_new_privs"] = next(
    (line.split(":", 1)[1].strip() for line in status.splitlines() if line.startswith("NoNewPrivs:")),
    "",
)
print(json.dumps(out))
"""
    result = sandbox.runner.run(
        SandboxRequest(
            command=("python", "-c", script),
            task_id="isolation",
            env={"EXPLICIT_OK": "visible-value"},
            timeout_s=30.0,
        )
    )
    assert result.exit_code == 0, result.stderr
    assert secret_content not in result.stdout
    assert secret_content not in result.stderr
    assert host_secret not in result.stdout
    assert control_secret not in result.stdout
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert payload["uid"] == 10002
    assert payload["gid"] == 10002
    assert payload["euid"] == 10002
    assert payload["host_secret"] is None
    assert payload["control_secret"] is None
    assert payload["explicit"] == "visible-value"
    assert payload["home"] == "/tmp"
    assert payload["proxy"] == "http://egress-proxy:3128"
    assert payload["host_file"] in {"FileNotFoundError", "NotADirectoryError", "PermissionError", "OSError"}
    assert payload["docker_sock"] is False
    assert payload["docker_sock_mount"] is False
    assert payload["mount_leak"] is False
    assert payload["root_write"] != "WROTE"
    assert payload["tmp_write"] == "tmp-ok"
    assert "ro" in payload["root_opts"].split(",")
    assert payload["cap_eff"] == "0000000000000000"
    assert payload["no_new_privs"] == "1"
    _assert_no_residue(result)


def test_wall_clock_timeout_removes_container(sandbox: SimpleNamespace) -> None:
    spec = replace(sandbox.spec, timeout_s=30.0)
    runner = SandboxRunner(spec)
    started = time.monotonic()
    result = runner.run(
        SandboxRequest(
            command=(
                "python",
                "-u",
                "-c",
                "import time; print('sleeping', flush=True); time.sleep(60)",
            ),
            task_id="timeout-cleanup",
            timeout_s=2.5,
        )
    )
    elapsed = time.monotonic() - started
    assert result.timed_out is True
    assert result.exit_code == 124
    assert "sleeping" in result.stdout
    assert result.container_id != ""
    assert elapsed < 30.0
    _assert_no_residue(result)


def test_no_traceproof_sandbox_containers_or_networks_remain() -> None:
    containers = _docker_lines(
        "ps",
        "-a",
        "--filter",
        "label=traceproof.sandbox=1",
        "--format",
        "{{.Names}}",
    )
    assert containers == []
    networks = _docker_lines(
        "network",
        "ls",
        "--filter",
        "label=traceproof.sandbox=1",
        "--format",
        "{{.Name}}",
    )
    assert networks == []

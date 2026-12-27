"""MS5 Wave 5.1（G5-1 / V8）：沙箱策略、命令构造、超时清理的单元测试。

不需要 Docker 守护进程：Docker 控制面通过 FakeExecutor 注入；
真实 subprocess 超时路径用本机 Python 进程验证。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from traceproof.config import load_config
from traceproof.runners.sandbox import (
    CLEANUP_ATTEMPTS,
    DEMO_SUT_HOST,
    MAX_CPUS,
    MAX_MEMORY_MB,
    MAX_TIMEOUT_S,
    PROXY_ALIAS,
    DockerCommandTimeout,
    DockerResult,
    SandboxError,
    SandboxExecutor,
    SandboxPolicyError,
    SandboxRequest,
    SandboxResult,
    SandboxRunner,
    SandboxSpec,
    SubprocessDockerExecutor,
    build_task_container_args,
    build_task_env,
)


class FakeExecutor(SandboxExecutor):
    """按 docker 子命令脚本化的假执行器（仅用于控制面单测）。"""

    def __init__(
        self,
        *,
        image_rc: int = 0,
        image_stdout: str = "sha256:abc123\n",
        proxy_rc: int = 0,
        proxy_stdout: str = "proxy-id-1\n",
        ready_rc: int = 0,
        task_handler=None,
        rm_rc: int = 0,
        rm_fail_first: int = 0,
        network_rm_rc: int = 0,
    ) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.timeouts: list[float | None] = []
        self.image_rc = image_rc
        self.image_stdout = image_stdout
        self.proxy_rc = proxy_rc
        self.proxy_stdout = proxy_stdout
        self.ready_rc = ready_rc
        self.task_handler = task_handler
        self.rm_rc = rm_rc
        self.rm_fail_first = rm_fail_first
        self.network_rm_rc = network_rm_rc

    def run(self, args, *, timeout_s: float | None = None) -> DockerResult:
        command = tuple(args)
        self.calls.append(command)
        self.timeouts.append(timeout_s)
        if command[0] == "image":
            stderr = "" if self.image_rc == 0 else "Error: No such image"
            return DockerResult(command, self.image_rc, self.image_stdout, stderr)
        if command[0] == "network":
            if command[1] == "create":
                return DockerResult(command, 0, "net-id\n")
            if command[1] == "rm":
                stderr = "" if self.network_rm_rc == 0 else "network rm boom"
                return DockerResult(command, self.network_rm_rc, "", stderr)
            return DockerResult(command, 0)
        if command[0] == "run":
            if "-d" in command:
                stderr = "" if self.proxy_rc == 0 else "proxy boom"
                stdout = self.proxy_stdout if self.proxy_rc == 0 else ""
                return DockerResult(command, self.proxy_rc, stdout, stderr)
            return self._run_task(command, timeout_s)
        if command[0] == "exec":
            stderr = "" if self.ready_rc == 0 else "connection refused"
            return DockerResult(command, self.ready_rc, "", stderr)
        if command[0] == "rm":
            rc = self.rm_rc
            if self.rm_fail_first > 0:
                self.rm_fail_first -= 1
                rc = 1
            stderr = "" if rc == 0 else "No such container"
            return DockerResult(command, rc, "", stderr)
        return DockerResult(command, 0)

    def _run_task(self, command: tuple[str, ...], timeout_s: float | None) -> DockerResult:
        cidfile = Path(command[command.index("--cidfile") + 1])
        if self.task_handler is not None:
            return self.task_handler(command, cidfile, timeout_s)
        cidfile.write_text("cid-task-1\n", encoding="utf-8")
        return DockerResult(command, 0, "hello\n", "")


def _task_calls(executor: FakeExecutor) -> list[tuple[str, ...]]:
    return [call for call in executor.calls if call[0] == "run" and "-d" not in call]


def _proxy_calls(executor: FakeExecutor) -> list[tuple[str, ...]]:
    return [call for call in executor.calls if call[0] == "run" and "-d" in call]


def _arg_values(args: tuple[str, ...], flag: str) -> list[str]:
    return [args[index + 1] for index, value in enumerate(args) if value == flag and index + 1 < len(args)]


def _env_map(args: tuple[str, ...]) -> dict[str, str]:
    env: dict[str, str] = {}
    for value in _arg_values(args, "-e"):
        key, _, raw = value.partition("=")
        env[key] = raw
    return env


def test_default_config_disables_real_env_and_pins_demo() -> None:
    config = load_config()
    assert config.runner.allow_real_env is False
    spec = SandboxSpec.from_config(config)
    assert spec.allow_real_env is False
    assert spec.effective_allowlist() == ("demo-sut",)
    assert spec.image == config.sandbox.image == "traceproof-runner:local"
    assert spec.read_only_root is config.sandbox.read_only_root is True
    assert spec.tmpfs == config.sandbox.tmpfs
    assert spec.cpus == pytest.approx(float(config.sandbox.cpus))
    assert spec.memory_mb == config.sandbox.memory_mb
    assert spec.timeout_s == pytest.approx(float(config.sandbox.timeout_s))
    assert spec.demo_base_url == config.runner.demo_base_url
    assert spec.user == "10002:10002"
    assert not spec.user.startswith("0")
    runner = SandboxRunner(spec, executor=FakeExecutor())
    assert runner.allowed_hosts == ("demo-sut",)
    assert runner.host_map == {DEMO_SUT_HOST: "host.docker.internal:8790"}


def test_spec_from_config_propagates_allowlist_and_switch() -> None:
    config = load_config()
    config = config.model_copy(
        update={
            "runner": config.runner.model_copy(
                update={"allow_real_env": True, "demo_base_url": "http://127.0.0.1:9999"}
            ),
            "sandbox": config.sandbox.model_copy(
                update={
                    "egress_allowlist": "demo-sut, Example.COM:443",
                    "timeout_s": 42,
                    "read_only_root": True,
                }
            ),
        }
    )
    spec = SandboxSpec.from_config(config)
    assert spec.allow_real_env is True
    assert spec.effective_allowlist() == ("demo-sut", "example.com:443")
    assert spec.timeout_s == 42.0
    assert spec.default_host_map() == {
        DEMO_SUT_HOST: "host.docker.internal:9999",
        "127.0.0.1": "host.docker.internal",
        "localhost": "host.docker.internal",
    }


def test_non_demo_target_rejected_before_any_docker_call_when_real_env_disabled() -> None:
    spec = SandboxSpec(
        allow_real_env=False,
        egress_allowlist=("demo-sut", "example.com:443"),
    )
    executor = FakeExecutor()
    runner = SandboxRunner(spec, executor=executor)
    assert runner.allowed_hosts == ("demo-sut",)
    for target in (
        "https://example.com/",
        "http://example.com:80/",
        "https://example.com:443/path",
        "http://127.0.0.1:9999/not-demo-port",
    ):
        executor.calls.clear()
        with pytest.raises(SandboxPolicyError, match="只允许 demo SUT"):
            runner.run(SandboxRequest(command=("echo", "hi"), target_url=target))
        assert executor.calls == []


def test_demo_targets_allowed_and_rewritten_when_real_env_disabled() -> None:
    spec = SandboxSpec(allow_real_env=False, demo_base_url="http://127.0.0.1:8790")
    executor = FakeExecutor()
    runner = SandboxRunner(spec, executor=executor)
    result = runner.run(
        SandboxRequest(
            command=("python", "-c", "print('demo')"),
            task_id="demo-1",
            target_url="http://127.0.0.1:8790/foo?x=1",
        )
    )
    assert result.target_url == "http://demo-sut:8790/foo?x=1"
    assert result.allowed_hosts == ("demo-sut",)
    (task_args,) = _task_calls(executor)
    env = _env_map(task_args)
    assert env["TRACEPROOF_TARGET_URL"] == "http://demo-sut:8790/foo?x=1"
    assert spec.demo_container_url("/health") == "http://demo-sut:8790/health"

    direct = runner.run(
        SandboxRequest(
            command=("echo", "ok"),
            target_url="http://demo-sut:8790/direct",
        )
    )
    assert direct.target_url == "http://demo-sut:8790/direct"
    assert _env_map(_task_calls(executor)[-1])["TRACEPROOF_TARGET_URL"] == "http://demo-sut:8790/direct"


def test_allow_real_env_true_requires_target_in_allowlist_host_port() -> None:
    spec = SandboxSpec(
        allow_real_env=True,
        egress_allowlist=("demo-sut", "example.com:443", "api.test"),
    )
    accepted_executor = FakeExecutor()
    runner = SandboxRunner(spec, executor=accepted_executor)
    assert runner.allowed_hosts == ("demo-sut", "example.com:443", "api.test")
    accepted = runner.run(SandboxRequest(command=("echo", "ok"), target_url="https://example.com/path?q=1"))
    assert accepted.target_url == "https://example.com/path?q=1"
    (proxy_args,) = _proxy_calls(accepted_executor)
    assert _arg_values(proxy_args, "--allow") == ["demo-sut", "example.com:443", "api.test"]

    api_run = runner.run(SandboxRequest(command=("echo", "api"), target_url="http://api.test/"))
    assert api_run.target_url == "http://api.test/"
    assert len(_task_calls(accepted_executor)) == 2

    for target in ("https://example.com:8443/", "https://evil.example/", "http://example.com:80/"):
        rejected_executor = FakeExecutor()
        rejected_runner = SandboxRunner(spec, executor=rejected_executor)
        with pytest.raises(SandboxPolicyError, match="不在沙箱出网白名单"):
            rejected_runner.run(SandboxRequest(command=("echo", "no"), target_url=target))
        assert rejected_executor.calls == []


def test_task_container_hardening_and_proxy_wiring(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRACEPROOF_SECRET_ENV", "super-secret-host-value")
    spec = SandboxSpec(cpus=0.5, memory_mb=256, timeout_s=12.5, read_only_root=True)
    executor = FakeExecutor()
    runner = SandboxRunner(spec, executor=executor)
    result = runner.run(
        SandboxRequest(
            command=("python", "-c", "print('hi')"),
            task_id="task-1",
            env={"FOO": "bar", "CUSTOM": "a=b"},
        )
    )

    assert isinstance(result, SandboxResult)
    assert result.exit_code == 0
    assert result.stdout == "hello\n"
    assert result.stderr == ""
    assert result.digest == "sha256:abc123"
    assert result.container_id == "cid-task-1"
    assert result.allowed_hosts == ("demo-sut",)
    assert result.task_id == "task-1"
    assert result.timed_out is False
    assert result.image == "traceproof-runner:local"
    assert result.proxy_container_id == "proxy-id-1"
    assert result.target_url is None
    assert result.duration_s >= 0
    assert result.container_name.startswith("traceproof-sbx-")
    assert len(result.sandbox_id) == 12
    assert result.cleanup_warnings == ()

    (task_args,) = _task_calls(executor)
    assert task_args[:2] == ("run", "--rm")
    assert _arg_values(task_args, "--user") == ["10002:10002"]
    assert "--read-only" in task_args
    assert _arg_values(task_args, "--tmpfs") == [spec.tmpfs]
    assert _arg_values(task_args, "--cpus") == ["0.5"]
    assert _arg_values(task_args, "--memory") == ["256m"]
    assert _arg_values(task_args, "--pids-limit") == ["512"]
    assert _arg_values(task_args, "--cap-drop") == ["ALL"]
    assert _arg_values(task_args, "--security-opt") == ["no-new-privileges"]
    assert _arg_values(task_args, "--label") == [
        "traceproof.sandbox=1",
        f"traceproof.sandbox.id={result.sandbox_id}",
        "traceproof.sandbox.role=task",
    ]
    task_network = _arg_values(task_args, "--network")[0]
    assert task_network == f"traceproof-sbx-{result.sandbox_id}-int"
    assert task_args[-4:] == ("traceproof-runner:local", "python", "-c", "print('hi')")

    forbidden = {
        "--privileged",
        "-v",
        "--volume",
        "--mount",
        "--pid",
        "--ipc",
        "--uts",
        "--userns",
        "--device",
        "--cap-add",
    }
    assert not (forbidden & set(task_args))
    assert all("docker.sock" not in arg for arg in task_args)
    assert "host" not in _arg_values(task_args, "--network")

    env = _env_map(task_args)
    assert env["HTTP_PROXY"] == f"http://{PROXY_ALIAS}:3128"
    assert env["HTTPS_PROXY"] == f"http://{PROXY_ALIAS}:3128"
    assert env["http_proxy"] == f"http://{PROXY_ALIAS}:3128"
    assert env["https_proxy"] == f"http://{PROXY_ALIAS}:3128"
    assert env["NO_PROXY"] == ""
    assert env["no_proxy"] == ""
    assert env["HOME"] == "/tmp"
    assert env["TMPDIR"] == "/tmp"
    assert env["FOO"] == "bar"
    assert env["CUSTOM"] == "a=b"
    assert "TRACEPROOF_TARGET_URL" not in env
    joined_task = "\x00".join(task_args)
    assert "TRACEPROOF_SECRET_ENV" not in joined_task
    assert "super-secret-host-value" not in joined_task

    (proxy_args,) = _proxy_calls(executor)
    assert _arg_values(proxy_args, "--user") == ["10002:10002"]
    assert "--read-only" in proxy_args
    assert "--rm" in proxy_args
    assert _arg_values(proxy_args, "--allow") == ["demo-sut"]
    assert _arg_values(proxy_args, "--map") == ["demo-sut=host.docker.internal:8790"]
    assert "--add-host" in proxy_args
    assert _arg_values(proxy_args, "--network") == [f"traceproof-sbx-{result.sandbox_id}-eg"]
    image_index = proxy_args.index("traceproof-runner:local")
    assert proxy_args[image_index + 1 : image_index + 4] == (
        "python",
        "-m",
        "traceproof.runners.sandbox_proxy",
    )
    proxy_name = _arg_values(proxy_args, "--name")[0]
    assert all("docker.sock" not in arg for arg in proxy_args)
    assert not (forbidden & set(proxy_args))

    network_creates = [call for call in executor.calls if call[:2] == ("network", "create")]
    assert len(network_creates) == 2
    internal_create = next(call for call in network_creates if task_network in call)
    egress_create = next(call for call in network_creates if f"traceproof-sbx-{result.sandbox_id}-eg" in call)
    assert "--internal" in internal_create
    assert "--internal" not in egress_create
    connect_calls = [call for call in executor.calls if call[:2] == ("network", "connect")]
    assert connect_calls == [
        (
            "network",
            "connect",
            "--alias",
            "egress-proxy",
            task_network,
            proxy_name,
        )
    ]

    task_index = executor.calls.index(task_args)
    assert executor.timeouts[task_index] == pytest.approx(spec.timeout_s)
    cleanup_after_task = executor.calls[task_index + 1 :]
    assert ("rm", "-f", result.container_name) in cleanup_after_task
    assert ("rm", "-f", proxy_name) in cleanup_after_task
    assert ("network", "rm", task_network) in cleanup_after_task
    assert ("network", "rm", f"traceproof-sbx-{result.sandbox_id}-eg") in cleanup_after_task


def test_task_timeout_forces_rm_and_returns_124() -> None:
    def timeout_handler(command, cidfile, timeout_s):
        cidfile.write_text("cid-timeout-1\n", encoding="utf-8")
        raise DockerCommandTimeout(
            command_args=command,
            timeout_s=timeout_s,
            stdout="partial-out",
            stderr="partial-err",
        )

    spec = SandboxSpec(timeout_s=10.0)
    executor = FakeExecutor(task_handler=timeout_handler)
    runner = SandboxRunner(spec, executor=executor)
    result = runner.run(SandboxRequest(command=("sleep", "999"), task_id="slow-task", timeout_s=7.5))
    assert result.timed_out is True
    assert result.exit_code == 124
    assert result.stdout == "partial-out"
    assert result.stderr == "partial-err"
    assert result.container_id == "cid-timeout-1"
    assert result.task_id == "slow-task"

    (task_args,) = _task_calls(executor)
    task_index = executor.calls.index(task_args)
    assert executor.timeouts[task_index] == pytest.approx(7.5)
    task_name = _arg_values(task_args, "--name")[0]
    proxy_name = _arg_values(_proxy_calls(executor)[0], "--name")[0]
    assert ("rm", "-f", task_name) in executor.calls[task_index + 1 :]
    assert ("rm", "-f", proxy_name) in executor.calls[task_index + 1 :]
    assert ("network", "rm", _arg_values(task_args, "--network")[0]) in executor.calls[task_index + 1 :]
    # 超时路径显式 rm -f 任务容器恰好一次
    assert executor.calls.count(("rm", "-f", task_name)) == 1


def test_request_timeout_above_spec_is_capped_to_spec() -> None:
    spec = SandboxSpec(timeout_s=10.0)
    executor = FakeExecutor()
    runner = SandboxRunner(spec, executor=executor)
    result = runner.run(SandboxRequest(command=("echo", "hi"), timeout_s=MAX_TIMEOUT_S))
    assert result.timed_out is False
    (task_args,) = _task_calls(executor)
    task_index = executor.calls.index(task_args)
    assert executor.timeouts[task_index] == pytest.approx(10.0)


def test_timeout_cleanup_failure_is_reported_and_retried() -> None:
    def timeout_handler(command, cidfile, timeout_s):
        cidfile.write_text("cid-timeout-cleanup\n", encoding="utf-8")
        raise DockerCommandTimeout(
            command_args=command,
            timeout_s=timeout_s,
            stdout="partial-out",
            stderr="partial-err",
        )

    spec = SandboxSpec(timeout_s=10.0)
    executor = FakeExecutor(task_handler=timeout_handler, rm_rc=1)
    runner = SandboxRunner(spec, executor=executor)
    result = runner.run(SandboxRequest(command=("sleep", "999"), task_id="timeout-cleanup-fail"))
    assert result.timed_out is True
    assert result.exit_code == 124
    task_name = result.container_name
    # 超时分支清理失败不会误置 task_removed_on_timeout，finally 再重试一轮
    assert executor.calls.count(("rm", "-f", task_name)) == CLEANUP_ATTEMPTS * 2
    # 超时分支与 finally 各记录一条任务容器清理告警；代理容器清理失败另记一条
    assert any(task_name in warning for warning in result.cleanup_warnings)
    assert len(result.cleanup_warnings) == 3


def test_task_cleanup_failure_records_warnings_without_losing_result() -> None:
    executor = FakeExecutor(rm_rc=1, network_rm_rc=1)
    runner = SandboxRunner(SandboxSpec(), executor=executor)
    result = runner.run(SandboxRequest(command=("echo", "hi"), task_id="cleanup-fail"))
    assert result.exit_code == 0
    assert result.stdout == "hello\n"
    assert result.timed_out is False
    task_name = result.container_name
    proxy_name = _arg_values(_proxy_calls(executor)[0], "--name")[0]
    assert executor.calls.count(("rm", "-f", task_name)) == CLEANUP_ATTEMPTS
    assert executor.calls.count(("rm", "-f", proxy_name)) == CLEANUP_ATTEMPTS
    assert len(result.cleanup_warnings) == 4
    assert any(task_name in warning for warning in result.cleanup_warnings)
    assert any(proxy_name in warning for warning in result.cleanup_warnings)
    assert any("内部网络" in warning for warning in result.cleanup_warnings)
    assert any("出网网络" in warning for warning in result.cleanup_warnings)


def test_cleanup_failure_retried_until_success_has_no_warning() -> None:
    executor = FakeExecutor(rm_fail_first=1)
    runner = SandboxRunner(SandboxSpec(), executor=executor)
    result = runner.run(SandboxRequest(command=("echo", "hi"), task_id="cleanup-retry-ok"))
    assert result.exit_code == 0
    assert result.cleanup_warnings == ()
    assert executor.calls.count(("rm", "-f", result.container_name)) == 2


def test_missing_image_raises_without_creating_resources() -> None:
    executor = FakeExecutor(image_rc=1)
    runner = SandboxRunner(SandboxSpec(), executor=executor)
    with pytest.raises(SandboxError, match="docker build -f docker/runner.Dockerfile"):
        runner.run(SandboxRequest(command=("echo", "hi")))
    assert len(executor.calls) == 1
    assert executor.calls[0][:2] == ("image", "inspect")


def test_proxy_start_failure_cleans_networks_and_proxy() -> None:
    executor = FakeExecutor(proxy_rc=1)
    runner = SandboxRunner(SandboxSpec(), executor=executor)
    with pytest.raises(SandboxError, match="启动沙箱出网代理失败"):
        runner.run(SandboxRequest(command=("echo", "hi")))
    assert _task_calls(executor) == []
    rm_calls = [call for call in executor.calls if call[0] == "rm"]
    assert len(rm_calls) == 1
    assert rm_calls[0][:2] == ("rm", "-f")
    assert rm_calls[0][2].endswith("-proxy")
    network_rm = [call for call in executor.calls if call[:2] == ("network", "rm")]
    assert len(network_rm) == 2


def test_proxy_never_ready_times_out_and_cleans_everything() -> None:
    executor = FakeExecutor(ready_rc=1)
    runner = SandboxRunner(
        SandboxSpec(),
        executor=executor,
        proxy_ready_timeout_s=0.03,
        poll_interval_s=0.005,
    )
    with pytest.raises(SandboxError, match="未在"):
        runner.run(SandboxRequest(command=("echo", "hi")))
    assert _task_calls(executor) == []
    proxy_name = _arg_values(_proxy_calls(executor)[0], "--name")[0]
    assert ("rm", "-f", proxy_name) in executor.calls
    network_rm = [call for call in executor.calls if call[:2] == ("network", "rm")]
    assert len(network_rm) == 2


@pytest.mark.parametrize(
    "overrides",
    [
        {"user": "0"},
        {"user": "0:0"},
        {"user": "root"},
        {"user": "root:root"},
        {"user": " 10002"},
        {"user": ""},
        {"user": "10002:10002:10002"},
        {"tmpfs": "tmp:rw"},
        {"tmpfs": "/tmp:rw\n--privileged"},
        {"tmpfs": "/tmp:rw,size=1g;--privileged"},
        {"image": "--privileged"},
        {"image": "bad image"},
        {"image": ""},
        {"cpus": 0},
        {"cpus": -1.0},
        {"cpus": float("inf")},
        {"cpus": True},
        {"cpus": MAX_CPUS + 0.01},
        {"memory_mb": 0},
        {"memory_mb": 8},
        {"memory_mb": True},
        {"memory_mb": MAX_MEMORY_MB + 1},
        {"timeout_s": 0},
        {"timeout_s": -1.0},
        {"timeout_s": float("nan")},
        {"timeout_s": float("inf")},
        {"timeout_s": MAX_TIMEOUT_S + 0.1},
        {"pids_limit": 0},
        {"pids_limit": True},
        {"egress_allowlist": ()},
        {"egress_allowlist": ("example.com:*",)},
        {"egress_allowlist": ("example.com:99999",)},
        {"egress_allowlist": ("*.example.com",)},
        {"egress_allowlist": ("bad host",)},
        {"demo_base_url": "ftp://demo"},
        {"demo_base_url": ""},
        {"demo_base_url": "http://"},
        {"read_only_root": "yes"},
    ],
)
def test_spec_validation_rejects_insecure_settings(overrides: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        SandboxSpec(**overrides)


def test_spec_accepts_non_root_user_and_normalizes_allowlist() -> None:
    spec = SandboxSpec(
        user="12345:12345",
        egress_allowlist=["Demo-SUT", "Example.COM:443"],
    )
    assert spec.user == "12345:12345"
    assert spec.egress_allowlist == ("demo-sut", "example.com:443")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"command": ()},
        {"command": "echo hi"},
        {"command": ("echo", None)},
        {"command": ("echo\x00", "x")},
        {"command": ("echo", "ok"), "task_id": ""},
        {"command": ("echo", "ok"), "task_id": "   "},
        {"command": ("echo", "ok"), "env": {"HTTP_PROXY": "http://evil:1"}},
        {"command": ("echo", "ok"), "env": {"https_proxy": "http://evil:1"}},
        {"command": ("echo", "ok"), "env": {"ALL_PROXY": "socks5://evil:1"}},
        {"command": ("echo", "ok"), "env": {"NO_PROXY": "*"}},
        {"command": ("echo", "ok"), "env": {"TRACEPROOF_TARGET_URL": "http://evil"}},
        {"command": ("echo", "ok"), "env": {"BAD-KEY": "1"}},
        {"command": ("echo", "ok"), "env": {"OK": None}},
        {"command": ("echo", "ok"), "env": {"OK": "a\x00b"}},
        {"command": ("echo", "ok"), "timeout_s": 0},
        {"command": ("echo", "ok"), "timeout_s": -1},
        {"command": ("echo", "ok"), "timeout_s": True},
        {"command": ("echo", "ok"), "timeout_s": float("nan")},
        {"command": ("echo", "ok"), "timeout_s": float("inf")},
        {"command": ("echo", "ok"), "timeout_s": MAX_TIMEOUT_S + 0.1},
    ],
)
def test_request_validation_rejects_unsafe_inputs(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        SandboxRequest(**kwargs)


def test_build_task_env_isolated_from_host_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRACEPROOF_SECRET_ENV", "host-secret-xyz")
    env = build_task_env()
    assert "TRACEPROOF_SECRET_ENV" not in env
    assert env["HTTP_PROXY"] == f"http://{PROXY_ALIAS}:3128"
    assert env["HTTPS_PROXY"] == f"http://{PROXY_ALIAS}:3128"
    assert env["HOME"] == "/tmp"
    assert env["TMPDIR"] == "/tmp"
    with_target = build_task_env({"FOO": "bar"}, target_url="http://demo-sut:8790/")
    assert with_target["FOO"] == "bar"
    assert with_target["TRACEPROOF_TARGET_URL"] == "http://demo-sut:8790/"
    with pytest.raises(SandboxPolicyError, match="保留"):
        build_task_env({"TRACEPROOF_TARGET_URL": "http://evil"})


def test_build_task_container_args_respects_read_only_config_and_rejects_bind_mounts() -> None:
    env = build_task_env()
    spec = SandboxSpec(read_only_root=False)
    args = build_task_container_args(
        spec,
        name="traceproof-sbx-test",
        network="traceproof-sbx-test-int",
        cidfile="/tmp/container.id",
        command=("echo", "hi"),
        env=env,
        sandbox_id="test",
    )
    assert "--read-only" not in args
    assert "--tmpfs" in args
    assert "--volume" not in args
    assert not any("docker.sock" in arg for arg in args)


def test_default_host_map_for_non_loopback_demo_base_url() -> None:
    spec = SandboxSpec(demo_base_url="http://demo.internal.test:8790")
    assert spec.default_host_map() == {DEMO_SUT_HOST: "demo.internal.test:8790"}
    runner = SandboxRunner(spec, executor=FakeExecutor(), host_map={"demo-sut": "10.1.2.3:9000"})
    assert runner.host_map == {DEMO_SUT_HOST: "10.1.2.3:9000"}
    with pytest.raises(SandboxPolicyError, match="主机映射"):
        SandboxRunner(spec, executor=FakeExecutor(), host_map={"bad host": "127.0.0.1:1"})


def test_subprocess_executor_real_timeout_and_missing_binary() -> None:
    executor = SubprocessDockerExecutor(sys.executable)
    ok = executor.run(("-c", "print('ok')"), timeout_s=5)
    assert ok.returncode == 0
    assert ok.stdout.strip() == "ok"

    with pytest.raises(DockerCommandTimeout) as excinfo:
        executor.run(("-c", "import time; time.sleep(5)"), timeout_s=0.15)
    assert excinfo.value.timeout_s == pytest.approx(0.15)
    assert excinfo.value.command_args[0] == "-c"

    missing = SubprocessDockerExecutor("traceproof-missing-docker-binary-xyz")
    with pytest.raises(SandboxError, match="Docker CLI 不可用"):
        missing.run(("version",), timeout_s=1)

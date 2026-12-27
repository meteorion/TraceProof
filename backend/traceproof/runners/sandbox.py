"""每任务 Docker 沙箱执行（MS5 Wave 5.1 / G5-1 / V8）。

设计要点：

- 每个任务一个一次性容器：``--rm``、非 root（显式 ``--user``，默认 ``10002:10002``）、
  根文件系统 ``--read-only`` + ``--tmpfs``、CPU/内存限制、不挂载任何宿主目录、
  不提供 ``/var/run/docker.sock``、``--privileged`` 永不出现、丢弃全部 capability；
- 默认不继承控制进程环境变量，只注入代理变量、``HOME``/``TMPDIR`` 和调用方显式
  传入的 ``env``（代理相关变量与 ``TRACEPROOF_TARGET_URL`` 保留，不允许覆盖）；
- 任务容器只接入 ``--internal`` 网络，唯一对端是双网络代理容器
  ``egress-proxy``（运行同一镜像中的 :mod:`traceproof.runners.sandbox_proxy`）；
  代理只转发配置白名单内的 ``host[:port]``；
- ``runner.allow_real_env`` 默认 ``false``：只允许 demo SUT 目标（``demo-sut``
  逻辑主机，或与 ``runner.demo_base_url`` 完全匹配的地址并重写为
  ``demo-sut:<port>``），非 demo 目标在启动任何 Docker 资源前拒绝；
- 墙钟超时由控制面 ``subprocess`` timeout 强制执行，超时后显式 ``docker rm -f``
  清理任务容器，并清理代理容器与两个临时网络；
- Docker 命令通过可注入的 :class:`SandboxExecutor` 执行，便于单元测试；
  真实执行使用 :class:`SubprocessDockerExecutor`。

控制面返回 :class:`SandboxResult`，包含退出码、stdout/stderr、镜像 digest、
容器 ID、允许出网的 hosts 等。
"""

from __future__ import annotations

import logging
import math
import re
import subprocess
import tempfile
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Protocol
from urllib.parse import SplitResult, urlsplit, urlunsplit

from traceproof.runners.sandbox_proxy import (
    DEFAULT_PROXY_PORT,
    Allowlist,
    AllowlistError,
    format_allow_rules,
    normalize_host,
    parse_allow_entries,
    parse_host_map,
)

if TYPE_CHECKING:
    from traceproof.config import AppConfig

DEMO_SUT_HOST = "demo-sut"
PROXY_ALIAS = "egress-proxy"
RUNNER_USER = "10002:10002"
DEFAULT_CONTROL_TIMEOUT_S = 30.0
TASK_EXIT_TIMEOUT = 124
MAX_CPUS = 8.0
MAX_MEMORY_MB = 8192
MAX_TIMEOUT_S = 3600.0
CLEANUP_ATTEMPTS = 2
_PROXY_TMPFS = "/tmp:rw,noexec,nosuid,size=16m"
_IMAGE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:@-]*$")
_TMPFS_RE = re.compile(r"^/[A-Za-z0-9._/-]+(?::[A-Za-z0-9=,._-]+)?$")
_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_RESERVED_ENV_UPPER = frozenset(
    {
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "TRACEPROOF_TARGET_URL",
    }
)

logger = logging.getLogger(__name__)


class SandboxError(RuntimeError):
    """沙箱执行基础设施错误（Docker 不可用、命令失败等）。"""


class SandboxPolicyError(SandboxError, ValueError):
    """沙箱策略/配置校验失败（含 V8 负向）。"""


class DockerCommandTimeout(SandboxError):
    """Docker 控制面命令超过墙钟超时。"""

    def __init__(
        self,
        *,
        command_args: Sequence[str],
        timeout_s: float | None,
        stdout: str = "",
        stderr: str = "",
    ) -> None:
        self.command_args = tuple(command_args)
        self.timeout_s = timeout_s
        self.stdout = stdout
        self.stderr = stderr
        action = self.command_args[0] if self.command_args else ""
        super().__init__(f"Docker 命令超时（{timeout_s}s）：docker {action}")


@dataclass(frozen=True)
class DockerResult:
    """一次 ``docker`` 控制面调用的结果。"""

    command_args: tuple[str, ...]
    returncode: int
    stdout: str = ""
    stderr: str = ""


class SandboxExecutor(Protocol):
    """可注入的 Docker 命令执行器。"""

    def run(
        self,
        args: Sequence[str],
        *,
        timeout_s: float | None = None,
        input: str | None = None,
    ) -> DockerResult: ...


def _as_text(value: str | bytes | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


class SubprocessDockerExecutor:
    """真实执行器：调用本机 ``docker`` CLI，强制墙钟 timeout。"""

    def __init__(self, docker_bin: str = "docker") -> None:
        self._docker_bin = docker_bin

    @property
    def docker_bin(self) -> str:
        return self._docker_bin

    def run(
        self,
        args: Sequence[str],
        *,
        timeout_s: float | None = None,
        input: str | None = None,
    ) -> DockerResult:
        command_args = tuple(str(arg) for arg in args)
        try:
            if input is None:
                completed = subprocess.run(
                    [self._docker_bin, *command_args],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    stdin=subprocess.DEVNULL,
                    timeout=timeout_s,
                    check=False,
                )
            else:
                completed = subprocess.run(
                    [self._docker_bin, *command_args],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    input=input,
                    timeout=timeout_s,
                    check=False,
                )
        except subprocess.TimeoutExpired as exc:
            raise DockerCommandTimeout(
                command_args=command_args,
                timeout_s=timeout_s,
                stdout=_as_text(exc.stdout),
                stderr=_as_text(exc.stderr),
            ) from exc
        except FileNotFoundError as exc:
            raise SandboxError(f"Docker CLI 不可用：{self._docker_bin}") from exc
        except OSError as exc:
            raise SandboxError(f"无法执行 Docker CLI：{exc}") from exc
        return DockerResult(
            command_args=command_args,
            returncode=completed.returncode,
            stdout=completed.stdout or "",
            stderr=completed.stderr or "",
        )


def _validate_env_value(key: str, value: str) -> None:
    if not isinstance(key, str) or not _ENV_KEY_RE.match(key):
        raise SandboxPolicyError(f"非法环境变量名：{key!r}")
    if not isinstance(value, str) or "\x00" in value:
        raise SandboxPolicyError(f"环境变量 {key} 的值非法")


def _validate_extra_env_pair(key: str, value: str) -> None:
    _validate_env_value(key, value)
    if key.upper() in _RESERVED_ENV_UPPER:
        raise SandboxPolicyError(f"环境变量 {key} 由沙箱保留，不允许覆盖")


def _parse_demo_base_url(demo_base_url: str) -> SplitResult:
    if not isinstance(demo_base_url, str) or not demo_base_url.strip():
        raise SandboxPolicyError("demo_base_url 不能为空")
    parsed = urlsplit(demo_base_url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise SandboxPolicyError(f"demo_base_url 非法：{demo_base_url!r}")
    try:
        normalize_host(parsed.hostname)
        port = parsed.port
    except (AllowlistError, ValueError) as exc:
        raise SandboxPolicyError(f"demo_base_url 非法：{demo_base_url!r}") from exc
    if port is not None and not 1 <= port <= 65535:
        raise SandboxPolicyError(f"demo_base_url 端口非法：{demo_base_url!r}")
    return parsed


def _demo_port(parsed: SplitResult) -> int:
    if parsed.port is not None:
        return parsed.port
    return 443 if parsed.scheme == "https" else 80


def _scrub_url(target_url: str) -> str:
    try:
        parsed = urlsplit(target_url)
        host = parsed.hostname or "?"
        port = parsed.port
    except ValueError:
        return "<invalid-url>"
    netloc = f"{host}:{port}" if port is not None else host
    return urlunsplit((parsed.scheme, netloc, parsed.path, "", ""))


def _format_cpus(cpus: float) -> str:
    return format(cpus, "g")


def build_task_env(
    extra_env: Mapping[str, str] | None = None,
    *,
    target_url: str | None = None,
) -> dict[str, str]:
    """构造任务容器环境变量（不继承宿主环境）。"""
    proxy_url = f"http://{PROXY_ALIAS}:{DEFAULT_PROXY_PORT}"
    env: dict[str, str] = {
        "HTTP_PROXY": proxy_url,
        "HTTPS_PROXY": proxy_url,
        "ALL_PROXY": proxy_url,
        "http_proxy": proxy_url,
        "https_proxy": proxy_url,
        "all_proxy": proxy_url,
        "NO_PROXY": "",
        "no_proxy": "",
        "HOME": "/tmp",
        "TMPDIR": "/tmp",
    }
    if extra_env:
        for key, value in extra_env.items():
            _validate_extra_env_pair(key, value)
            env[key] = value
    if target_url is not None:
        env["TRACEPROOF_TARGET_URL"] = target_url
    return env


@dataclass(frozen=True)
class SandboxSpec:
    """沙箱策略参数，与 ``config.toml [sandbox]`` / ``[runner]`` 对齐。"""

    image: str = "traceproof-runner:local"
    read_only_root: bool = True
    tmpfs: str = "/tmp:rw,noexec,nosuid,size=64m"
    cpus: float = 1.0
    memory_mb: int = 512
    timeout_s: float = 300.0
    egress_allowlist: tuple[str, ...] = (DEMO_SUT_HOST,)
    allow_real_env: bool = False
    demo_base_url: str = "http://127.0.0.1:8790"
    user: str = RUNNER_USER
    pids_limit: int = 512

    def __post_init__(self) -> None:
        if not isinstance(self.image, str) or not _IMAGE_RE.match(self.image):
            raise SandboxPolicyError(f"非法沙箱镜像名：{self.image!r}")
        if not isinstance(self.read_only_root, bool):
            raise SandboxPolicyError("read_only_root 必须为 bool")
        if not isinstance(self.tmpfs, str) or not _TMPFS_RE.match(self.tmpfs):
            raise SandboxPolicyError(f"非法 tmpfs 配置：{self.tmpfs!r}")
        if isinstance(self.cpus, bool) or not isinstance(self.cpus, (int, float)):
            raise SandboxPolicyError("cpus 必须为数值")
        if not math.isfinite(self.cpus) or not 0 < self.cpus <= MAX_CPUS:
            raise SandboxPolicyError(f"cpus 超出范围（0 < cpus <= {MAX_CPUS:g}）：{self.cpus!r}")
        if (
            isinstance(self.memory_mb, bool)
            or not isinstance(self.memory_mb, int)
            or not 16 <= self.memory_mb <= MAX_MEMORY_MB
        ):
            raise SandboxPolicyError(
                f"memory_mb 非法（16 <= memory_mb <= {MAX_MEMORY_MB}）：{self.memory_mb!r}"
            )
        if (
            isinstance(self.timeout_s, bool)
            or not isinstance(self.timeout_s, (int, float))
            or not math.isfinite(self.timeout_s)
            or self.timeout_s <= 0
            or self.timeout_s > MAX_TIMEOUT_S
        ):
            raise SandboxPolicyError(
                f"timeout_s 非法（0 < timeout_s <= {MAX_TIMEOUT_S:g}）：{self.timeout_s!r}"
            )
        if isinstance(self.pids_limit, bool) or not isinstance(self.pids_limit, int) or self.pids_limit <= 0:
            raise SandboxPolicyError(f"pids_limit 非法：{self.pids_limit!r}")
        self._validate_user()
        _parse_demo_base_url(self.demo_base_url)

        raw_allow: object = self.egress_allowlist
        if isinstance(raw_allow, str):
            raw_allow = (raw_allow,)
        if not isinstance(raw_allow, (tuple, list)):
            raise SandboxPolicyError("egress_allowlist 必须为字符串元组")
        try:
            rules = parse_allow_entries(raw_allow)
        except AllowlistError as exc:
            raise SandboxPolicyError(str(exc)) from exc
        object.__setattr__(self, "egress_allowlist", format_allow_rules(rules))
        object.__setattr__(self, "cpus", float(self.cpus))
        object.__setattr__(self, "memory_mb", int(self.memory_mb))
        object.__setattr__(self, "timeout_s", float(self.timeout_s))

    def _validate_user(self) -> None:
        user = self.user
        if not isinstance(user, str) or not user.strip() or user != user.strip():
            raise SandboxPolicyError(f"非法 --user：{user!r}")
        if any(ch.isspace() or ord(ch) < 32 for ch in user):
            raise SandboxPolicyError(f"非法 --user：{user!r}")
        parts = user.split(":")
        if len(parts) > 2 or not parts[0]:
            raise SandboxPolicyError(f"非法 --user：{user!r}")
        user_part = parts[0]
        if user_part.lower() == "root":
            raise SandboxPolicyError("沙箱容器禁止以 root 运行")
        if user_part.isdigit() and int(user_part) == 0:
            raise SandboxPolicyError("沙箱容器禁止以 uid 0 运行")

    @classmethod
    def from_config(cls, config: AppConfig) -> SandboxSpec:
        """从应用配置构造（``[sandbox]`` + ``[runner].allow_real_env`` / demo 地址）。"""
        sandbox = config.sandbox
        runner = config.runner
        raw_entries = tuple(part.strip() for part in sandbox.egress_allowlist.split(",") if part.strip())
        return cls(
            image=sandbox.image,
            read_only_root=sandbox.read_only_root,
            tmpfs=sandbox.tmpfs,
            cpus=float(sandbox.cpus),
            memory_mb=int(sandbox.memory_mb),
            timeout_s=float(sandbox.timeout_s),
            egress_allowlist=raw_entries,
            allow_real_env=bool(runner.allow_real_env),
            demo_base_url=runner.demo_base_url,
        )

    def effective_allowlist(self) -> tuple[str, ...]:
        """实际生效的白名单；``allow_real_env=false`` 时只有 demo SUT。"""
        if not self.allow_real_env:
            return (DEMO_SUT_HOST,)
        return self.egress_allowlist

    def demo_container_url(self, path: str = "/") -> str:
        """容器内访问 demo SUT 的稳定地址（走代理逻辑主机 ``demo-sut``）。"""
        parsed = _parse_demo_base_url(self.demo_base_url)
        port = _demo_port(parsed)
        suffix = path if path.startswith("/") else f"/{path}"
        return f"http://{DEMO_SUT_HOST}:{port}{suffix}"

    def authorize_target(self, target_url: str | None) -> str | None:
        """校验目标并返回容器侧应使用的目标 URL；拒绝时抛 SandboxPolicyError。"""
        if target_url is None:
            return None
        if not isinstance(target_url, str) or not target_url.strip():
            raise SandboxPolicyError("target_url 不能为空字符串")
        raw = target_url.strip()
        parsed = urlsplit(raw)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise SandboxPolicyError(f"目标 URL 非法：{_scrub_url(raw)}")
        try:
            host = normalize_host(parsed.hostname)
            port = parsed.port
        except (AllowlistError, ValueError) as exc:
            raise SandboxPolicyError(f"目标 URL 非法：{_scrub_url(raw)}") from exc
        if port is not None and not 1 <= port <= 65535:
            raise SandboxPolicyError(f"目标端口非法：{_scrub_url(raw)}")
        effective_port = port if port is not None else (443 if parsed.scheme == "https" else 80)

        if not self.allow_real_env:
            demo = _parse_demo_base_url(self.demo_base_url)
            demo_host = normalize_host(demo.hostname or "")
            demo_port = _demo_port(demo)
            if host == DEMO_SUT_HOST:
                return raw
            if parsed.scheme == demo.scheme and host == demo_host and effective_port == demo_port:
                rewritten = urlunsplit(
                    (
                        parsed.scheme,
                        f"{DEMO_SUT_HOST}:{effective_port}",
                        parsed.path or "/",
                        parsed.query,
                        parsed.fragment,
                    )
                )
                return rewritten
            raise SandboxPolicyError(
                f"allow_real_env=false 时只允许 demo SUT 目标（{DEMO_SUT_HOST}），拒绝：{_scrub_url(raw)}"
            )

        allowlist = parse_allow_entries(self.effective_allowlist())
        if not Allowlist(allowlist).allows(host, effective_port):
            raise SandboxPolicyError(f"目标不在沙箱出网白名单内：{_scrub_url(raw)}")
        return raw

    def default_host_map(self) -> dict[str, str]:
        """默认把逻辑主机 ``demo-sut`` 映射到宿主机 demo SUT 端口。"""
        demo = _parse_demo_base_url(self.demo_base_url)
        demo_host_raw = demo.hostname or "127.0.0.1"
        demo_port = _demo_port(demo)
        if demo_host_raw.lower() in {"127.0.0.1", "localhost", "::1"}:
            upstream_host = "host.docker.internal"
        else:
            upstream_host = normalize_host(demo_host_raw)
        mapping = {DEMO_SUT_HOST: f"{upstream_host}:{demo_port}"}
        if self.allow_real_env:
            # 真实环境模式允许直接以本机回环地址作为目标（如 demo SUT 的
            # http://127.0.0.1:8790）：容器内回环指向容器自身，必须经
            # 代理转发到宿主机网关，并保留目标请求端口。
            for loopback in ("127.0.0.1", "localhost"):
                mapping[loopback] = "host.docker.internal"
        return mapping


@dataclass(frozen=True)
class SandboxRequest:
    """一次任务容器执行请求。"""

    command: tuple[str, ...]
    task_id: str = "task"
    target_url: str | None = None
    env: Mapping[str, str] = field(default_factory=dict)
    timeout_s: float | None = None
    stdin: str | None = None

    def __post_init__(self) -> None:
        if isinstance(self.command, str):
            raise SandboxPolicyError("command 必须为参数元组/列表，不接受单个 shell 字符串")
        command = tuple(self.command)
        if not command:
            raise SandboxPolicyError("command 不能为空")
        for part in command:
            if not isinstance(part, str) or "\x00" in part:
                raise SandboxPolicyError(f"command 参数非法：{part!r}")
        object.__setattr__(self, "command", command)
        if not isinstance(self.task_id, str) or not self.task_id.strip():
            raise SandboxPolicyError("task_id 不能为空")
        if self.target_url is not None and not isinstance(self.target_url, str):
            raise SandboxPolicyError("target_url 必须为字符串或 None")
        if not isinstance(self.env, Mapping):
            raise SandboxPolicyError("env 必须为映射")
        for key, value in self.env.items():
            _validate_extra_env_pair(key, value)
        if self.stdin is not None and (not isinstance(self.stdin, str) or "\x00" in self.stdin):
            raise SandboxPolicyError("stdin 必须为字符串或 None，且不得包含 NUL")
        if self.timeout_s is not None:
            if (
                isinstance(self.timeout_s, bool)
                or not isinstance(self.timeout_s, (int, float))
                or not math.isfinite(self.timeout_s)
                or self.timeout_s <= 0
                or self.timeout_s > MAX_TIMEOUT_S
            ):
                raise SandboxPolicyError(
                    f"timeout_s 非法（0 < timeout_s <= {MAX_TIMEOUT_S:g}）：{self.timeout_s!r}"
                )
            object.__setattr__(self, "timeout_s", float(self.timeout_s))


@dataclass(frozen=True)
class SandboxResult:
    """任务容器执行结果。"""

    exit_code: int
    stdout: str
    stderr: str
    digest: str
    container_id: str
    allowed_hosts: tuple[str, ...]
    task_id: str = ""
    timed_out: bool = False
    duration_s: float = 0.0
    image: str = ""
    container_name: str = ""
    sandbox_id: str = ""
    target_url: str | None = None
    proxy_container_id: str = ""
    cleanup_warnings: tuple[str, ...] = ()


def build_task_container_args(
    spec: SandboxSpec,
    *,
    name: str,
    network: str,
    cidfile: str,
    command: Sequence[str],
    env: Mapping[str, str],
    sandbox_id: str,
    interactive: bool = False,
) -> tuple[str, ...]:
    """构造 ``docker run`` 参数（不含 ``docker`` 可执行文件本身）。"""
    if not command:
        raise SandboxPolicyError("command 不能为空")
    if not isinstance(name, str) or not name:
        raise SandboxPolicyError("容器名不能为空")
    if not isinstance(network, str) or not network:
        raise SandboxPolicyError("网络名不能为空")
    for key, value in env.items():
        _validate_env_value(key, value)

    args: list[str] = [
        "run",
        "--rm",
        *(["-i"] if interactive else []),
        "--name",
        name,
        "--cidfile",
        cidfile,
        "--label",
        "traceproof.sandbox=1",
        "--label",
        f"traceproof.sandbox.id={sandbox_id}",
        "--label",
        "traceproof.sandbox.role=task",
        "--user",
        spec.user,
    ]
    if spec.read_only_root:
        args.append("--read-only")
    args += [
        "--tmpfs",
        spec.tmpfs,
        "--cpus",
        _format_cpus(spec.cpus),
        "--memory",
        f"{spec.memory_mb}m",
        "--network",
        network,
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--pids-limit",
        str(spec.pids_limit),
    ]
    for key in sorted(env):
        args += ["-e", f"{key}={env[key]}"]
    args.append(spec.image)
    args.extend(command)
    return tuple(args)


class SandboxRunner:
    """每任务 Docker 沙箱执行器（含出网白名单代理与超时清理）。"""

    def __init__(
        self,
        spec: SandboxSpec,
        *,
        executor: SandboxExecutor | None = None,
        host_map: Mapping[str, str] | None = None,
        docker_bin: str = "docker",
        proxy_ready_timeout_s: float = 15.0,
        poll_interval_s: float = 0.15,
        control_timeout_s: float = DEFAULT_CONTROL_TIMEOUT_S,
    ) -> None:
        self.spec = spec
        self._executor: SandboxExecutor = executor or SubprocessDockerExecutor(docker_bin)
        raw_map = spec.default_host_map() if host_map is None else dict(host_map)
        try:
            map_entries = [f"{key}={value}" for key, value in raw_map.items()]
            self._host_map = parse_host_map(map_entries)
        except AllowlistError as exc:
            raise SandboxPolicyError(f"主机映射非法：{exc}") from exc
        self._proxy_ready_timeout_s = float(proxy_ready_timeout_s)
        self._poll_interval_s = float(poll_interval_s)
        self._control_timeout_s = float(control_timeout_s)

    @property
    def spec_config(self) -> SandboxSpec:
        return self.spec

    @property
    def host_map(self) -> dict[str, str]:
        return dict(self._host_map)

    @property
    def allowed_hosts(self) -> tuple[str, ...]:
        return self.spec.effective_allowlist()

    def _best_effort(self, args: Sequence[str], *, what: str) -> bool:
        """有界重试清理命令；成功返回 True，失败记录日志并返回 False。"""
        command = tuple(args)
        last_error = ""
        for attempt in range(1, CLEANUP_ATTEMPTS + 1):
            try:
                result = self._executor.run(command, timeout_s=self._control_timeout_s)
            except Exception as exc:  # noqa: BLE001 - 清理失败不能覆盖主结果，只记录告警
                last_error = f"{type(exc).__name__}: {exc}"
                logger.warning(
                    "沙箱清理步骤失败（%s，第 %d/%d 次）：%s",
                    what,
                    attempt,
                    CLEANUP_ATTEMPTS,
                    last_error,
                )
                continue
            if result.returncode == 0:
                return True
            detail = (result.stderr or result.stdout).strip()
            last_error = f"exit {result.returncode}：{detail}"
            logger.warning(
                "沙箱清理步骤失败（%s，第 %d/%d 次）：%s",
                what,
                attempt,
                CLEANUP_ATTEMPTS,
                last_error,
            )
        logger.error("沙箱清理失败（%s）：已重试 %d 次：%s", what, CLEANUP_ATTEMPTS, last_error)
        return False

    def _cleanup(self, args: Sequence[str], *, what: str, cleanup_warnings: list[str]) -> bool:
        if self._best_effort(args, what=what):
            return True
        warning = f"{what}清理失败（已重试 {CLEANUP_ATTEMPTS} 次）：{' '.join(args)}"
        cleanup_warnings.append(warning)
        return False

    def _run_control(self, args: Sequence[str], *, what: str) -> DockerResult:
        try:
            result = self._executor.run(args, timeout_s=self._control_timeout_s)
        except DockerCommandTimeout as exc:
            raise SandboxError(f"{what}超时（{self._control_timeout_s}s）") from exc
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip()
            raise SandboxError(f"{what}失败（exit {result.returncode}）：{detail}")
        return result

    def _inspect_image(self) -> str:
        image = self.spec.image
        args = ("image", "inspect", "--format", "{{.Id}}", image)
        try:
            result = self._executor.run(args, timeout_s=self._control_timeout_s)
        except DockerCommandTimeout as exc:
            raise SandboxError(f"检查沙箱镜像超时：{image}") from exc
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip()
            raise SandboxError(
                f"沙箱镜像不可用：{image}；请先构建："
                f"docker build -f docker/runner.Dockerfile -t {image} .；详情：{detail}"
            )
        lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
        if not lines:
            raise SandboxError(f"无法读取沙箱镜像 digest：{image}")
        return lines[-1]

    def _create_network(self, name: str, *, internal: bool, sandbox_id: str) -> None:
        args = ["network", "create", "--driver", "bridge"]
        if internal:
            args.append("--internal")
        args += [
            "--label",
            "traceproof.sandbox=1",
            "--label",
            f"traceproof.sandbox.id={sandbox_id}",
            "--label",
            f"traceproof.sandbox.role={'internal' if internal else 'egress'}",
            name,
        ]
        self._run_control(args, what=f"创建沙箱网络 {name}")

    def _start_proxy(self, *, proxy_name: str, egress_net: str, sandbox_id: str) -> str:
        spec = self.spec
        args: list[str] = [
            "run",
            "-d",
            "--rm",
            "--name",
            proxy_name,
            "--label",
            "traceproof.sandbox=1",
            "--label",
            f"traceproof.sandbox.id={sandbox_id}",
            "--label",
            "traceproof.sandbox.role=proxy",
            "--user",
            spec.user,
            "--read-only",
            "--tmpfs",
            _PROXY_TMPFS,
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--pids-limit",
            "128",
            "--network",
            egress_net,
            "-e",
            "HOME=/tmp",
            "-e",
            "TMPDIR=/tmp",
            "-e",
            "PYTHONDONTWRITEBYTECODE=1",
        ]
        if any("host.docker.internal" in upstream for upstream in self._host_map.values()):
            args += ["--add-host", "host.docker.internal:host-gateway"]
        args.append(spec.image)
        args += [
            "python",
            "-m",
            "traceproof.runners.sandbox_proxy",
            "--listen-host",
            "0.0.0.0",
            "--listen-port",
            str(DEFAULT_PROXY_PORT),
            "--connect-timeout-s",
            "10",
        ]
        for entry in self.allowed_hosts:
            args += ["--allow", entry]
        for logical in sorted(self._host_map):
            args += ["--map", f"{logical}={self._host_map[logical]}"]
        try:
            result = self._executor.run(args, timeout_s=self._control_timeout_s)
        except DockerCommandTimeout as exc:
            raise SandboxError("启动沙箱出网代理超时") from exc
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip()
            raise SandboxError(f"启动沙箱出网代理失败（exit {result.returncode}）：{detail}")
        lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
        return lines[-1] if lines else ""

    def _connect_proxy(self, *, internal_net: str, proxy_name: str) -> None:
        self._run_control(
            ("network", "connect", "--alias", PROXY_ALIAS, internal_net, proxy_name),
            what="连接出网代理到沙箱内部网络",
        )

    def _wait_proxy_ready(self, proxy_name: str) -> None:
        probe = [
            "exec",
            proxy_name,
            "python",
            "-c",
            (
                "import socket; "
                f"s=socket.create_connection(('127.0.0.1',{DEFAULT_PROXY_PORT}),timeout=0.5); "
                "s.close()"
            ),
        ]
        deadline = time.monotonic() + self._proxy_ready_timeout_s
        last_error = ""
        while True:
            remaining = deadline - time.monotonic()
            probe_timeout = min(5.0, max(0.5, remaining))
            try:
                result = self._executor.run(probe, timeout_s=probe_timeout)
            except DockerCommandTimeout:
                result = None
            except SandboxError as exc:
                last_error = str(exc)
                result = None
            if result is not None and result.returncode == 0:
                return
            if result is not None:
                last_error = (result.stderr or result.stdout).strip()
            if time.monotonic() >= deadline:
                raise SandboxError(f"沙箱出网代理未在 {self._proxy_ready_timeout_s}s 内就绪：{last_error}")
            time.sleep(self._poll_interval_s)

    @staticmethod
    def _read_cidfile(cidfile: Path) -> str:
        try:
            return cidfile.read_text(encoding="utf-8").strip()
        except OSError:
            return ""

    def run(self, request: SandboxRequest) -> SandboxResult:
        """执行一次任务容器，返回结果并确保任务/代理/网络均已清理。"""
        started = time.monotonic()
        spec = self.spec
        allowed_hosts = self.allowed_hosts
        container_target = spec.authorize_target(request.target_url)
        requested_timeout = float(request.timeout_s) if request.timeout_s is not None else spec.timeout_s
        timeout_s = min(requested_timeout, spec.timeout_s)
        if not math.isfinite(timeout_s) or timeout_s <= 0:
            raise SandboxPolicyError(f"timeout_s 非法：{timeout_s!r}")

        sandbox_id = uuid.uuid4().hex[:12]
        task_name = f"traceproof-sbx-{sandbox_id}"
        proxy_name = f"traceproof-sbx-{sandbox_id}-proxy"
        internal_net = f"traceproof-sbx-{sandbox_id}-int"
        egress_net = f"traceproof-sbx-{sandbox_id}-eg"

        task_attempted = False
        task_removed_on_timeout = False
        proxy_attempted = False
        internal_net_created = False
        egress_net_created = False

        timed_out = False
        exit_code = 1
        stdout = ""
        stderr = ""
        container_id = ""
        proxy_id = ""
        digest = ""
        cleanup_warnings: list[str] = []

        with tempfile.TemporaryDirectory(prefix="traceproof-sandbox-") as tmpdir:
            cidfile = Path(tmpdir) / "container.id"
            try:
                digest = self._inspect_image()

                self._create_network(internal_net, internal=True, sandbox_id=sandbox_id)
                internal_net_created = True
                self._create_network(egress_net, internal=False, sandbox_id=sandbox_id)
                egress_net_created = True

                proxy_attempted = True
                proxy_id = self._start_proxy(
                    proxy_name=proxy_name,
                    egress_net=egress_net,
                    sandbox_id=sandbox_id,
                )
                self._connect_proxy(internal_net=internal_net, proxy_name=proxy_name)
                self._wait_proxy_ready(proxy_name)

                env = build_task_env(request.env, target_url=container_target)
                interactive = request.stdin is not None
                task_args = build_task_container_args(
                    spec,
                    name=task_name,
                    network=internal_net,
                    cidfile=str(cidfile),
                    command=request.command,
                    env=env,
                    sandbox_id=sandbox_id,
                    interactive=interactive,
                )
                task_attempted = True
                try:
                    if interactive:
                        docker_result = self._executor.run(
                            task_args, timeout_s=timeout_s, input=request.stdin
                        )
                    else:
                        docker_result = self._executor.run(task_args, timeout_s=timeout_s)
                except DockerCommandTimeout as exc:
                    timed_out = True
                    exit_code = TASK_EXIT_TIMEOUT
                    stdout = exc.stdout
                    stderr = exc.stderr
                    container_id = self._read_cidfile(cidfile)
                    if self._cleanup(
                        ("rm", "-f", task_name),
                        what=f"删除超时任务容器 {task_name}",
                        cleanup_warnings=cleanup_warnings,
                    ):
                        task_removed_on_timeout = True
                else:
                    exit_code = docker_result.returncode
                    stdout = docker_result.stdout
                    stderr = docker_result.stderr
                    container_id = self._read_cidfile(cidfile)
            finally:
                if task_attempted and not task_removed_on_timeout:
                    self._cleanup(
                        ("rm", "-f", task_name),
                        what=f"删除任务容器 {task_name}",
                        cleanup_warnings=cleanup_warnings,
                    )
                if proxy_attempted:
                    self._cleanup(
                        ("rm", "-f", proxy_name),
                        what=f"删除出网代理容器 {proxy_name}",
                        cleanup_warnings=cleanup_warnings,
                    )
                if internal_net_created:
                    self._cleanup(
                        ("network", "rm", internal_net),
                        what=f"删除沙箱内部网络 {internal_net}",
                        cleanup_warnings=cleanup_warnings,
                    )
                if egress_net_created:
                    self._cleanup(
                        ("network", "rm", egress_net),
                        what=f"删除沙箱出网网络 {egress_net}",
                        cleanup_warnings=cleanup_warnings,
                    )

        return SandboxResult(
            exit_code=exit_code,
            stdout=stdout,
            stderr=stderr,
            digest=digest,
            container_id=container_id,
            allowed_hosts=allowed_hosts,
            task_id=request.task_id,
            timed_out=timed_out,
            duration_s=round(time.monotonic() - started, 3),
            image=spec.image,
            container_name=task_name,
            sandbox_id=sandbox_id,
            target_url=container_target,
            proxy_container_id=proxy_id,
            cleanup_warnings=tuple(cleanup_warnings),
        )


__all__ = [
    "DEMO_SUT_HOST",
    "PROXY_ALIAS",
    "RUNNER_USER",
    "CLEANUP_ATTEMPTS",
    "MAX_CPUS",
    "MAX_MEMORY_MB",
    "MAX_TIMEOUT_S",
    "DockerCommandTimeout",
    "DockerResult",
    "SandboxError",
    "SandboxExecutor",
    "SandboxPolicyError",
    "SandboxRequest",
    "SandboxResult",
    "SandboxRunner",
    "SandboxSpec",
    "SubprocessDockerExecutor",
    "build_task_container_args",
    "build_task_env",
]

"""沙箱出网白名单代理（MS5 G5-1 / V8）。

带外网能力的容器侧代理，只依赖 Python 标准库：

- 仅允许 ``--allow host`` 或 ``--allow host:port`` 白名单内的目标；
- ``--map logical=upstream[:port]`` 把白名单逻辑主机映射到真实上游
  （例如 ``demo-sut=host.docker.internal:8790``），真实执行环境可把逻辑主机
  映射到宿主机/内网可达的测试目标；
- 非白名单目标返回 ``403 Forbidden``；
- 支持 ``CONNECT``（HTTPS 隧道）和绝对 URI 形式的 HTTP 正向代理请求。

容器默认放在 Docker ``--internal`` 网络里，唯一能到达的对端是挂在双网络上的
本代理容器；本代理容器所在的外网网络默认由 Docker NAT 出网，但代理不会把非白名单
目标转发出去。
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from urllib.parse import urlsplit

DEFAULT_PROXY_PORT = 3128
DEFAULT_LISTEN_HOST = "0.0.0.0"
_HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?$")
_MAX_HEAD_BYTES = 64 * 1024
_READ_CHUNK = 64 * 1024
_HOP_BY_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "proxy-connection",
        "te",
        "trailer",
        "upgrade",
    }
)


class AllowlistError(ValueError):
    """白名单或主机映射条目不合法。"""


def normalize_host(host: str) -> str:
    """归一化并校验主机名（支持 IPv4/域名，不支持 IPv6 字面量）。"""
    if not isinstance(host, str):
        raise AllowlistError(f"非法 host：{host!r}")
    cleaned = host.strip().lower().rstrip(".")
    if not cleaned or not _HOST_RE.match(cleaned) or ".." in cleaned:
        raise AllowlistError(f"非法 host：{host!r}")
    labels = cleaned.split(".")
    if any(not label or label.startswith("-") or label.endswith("-") for label in labels):
        raise AllowlistError(f"非法 host：{host!r}")
    return cleaned


def parse_host_port(text: str, *, default_port: int | None) -> tuple[str, int | None]:
    """解析 ``host`` 或 ``host:port``，返回归一化 host 与端口。"""
    if not isinstance(text, str):
        raise AllowlistError(f"非法 host:port：{text!r}")
    raw = text.strip()
    if not raw:
        raise AllowlistError("host 为空")
    host_part, sep, port_part = raw.rpartition(":")
    if sep:
        if not port_part.isdigit():
            raise AllowlistError(f"非法 host:port：{text!r}")
        port = int(port_part)
        if not 1 <= port <= 65535:
            raise AllowlistError(f"端口越界：{text!r}")
        return normalize_host(host_part), port
    return normalize_host(raw), default_port


@dataclass(frozen=True)
class AllowRule:
    """单条白名单规则；``port is None`` 表示允许该主机的任意端口。"""

    host: str
    port: int | None = None

    def matches(self, host: str, port: int) -> bool:
        return host == self.host and (self.port is None or self.port == port)


class Allowlist:
    def __init__(self, rules: Iterable[AllowRule]) -> None:
        self.rules = tuple(dict.fromkeys(rules))

    def allows(self, host: str, port: int) -> bool:
        return any(rule.matches(host, port) for rule in self.rules)

    def __bool__(self) -> bool:
        return bool(self.rules)

    def __repr__(self) -> str:
        return f"Allowlist({self.rules!r})"


def parse_allow_entries(entries: Iterable[str]) -> tuple[AllowRule, ...]:
    """解析逗号分隔/多条 ``host[:port]`` 白名单，至少一条。"""
    rules: list[AllowRule] = []
    for entry in entries:
        if not isinstance(entry, str):
            raise AllowlistError(f"非法白名单条目：{entry!r}")
        for token in entry.split(","):
            token = token.strip()
            if not token:
                continue
            host, port = parse_host_port(token, default_port=None)
            rules.append(AllowRule(host, port))
    if not rules:
        raise AllowlistError("出网白名单为空")
    return tuple(dict.fromkeys(rules))


def format_allow_rules(rules: Sequence[AllowRule]) -> tuple[str, ...]:
    return tuple(f"{rule.host}:{rule.port}" if rule.port is not None else rule.host for rule in rules)


def parse_host_map(entries: Iterable[str]) -> dict[str, str]:
    """解析 ``logical=upstream[:port]`` 映射；逻辑主机归一化，上游保留原字符串。"""
    mapping: dict[str, str] = {}
    for entry in entries:
        if not isinstance(entry, str):
            raise AllowlistError(f"非法主机映射：{entry!r}")
        token = entry.strip()
        if not token:
            continue
        logical, sep, upstream = token.partition("=")
        if not sep or not upstream.strip():
            raise AllowlistError(f"主机映射需为 logical=upstream[:port]：{entry!r}")
        logical_host = normalize_host(logical)
        upstream_host, port = parse_host_port(upstream, default_port=None)
        mapping[logical_host] = f"{upstream_host}:{port}" if port is not None else upstream_host
    return mapping


def resolve_upstream(host: str, port: int, host_map: Mapping[str, str]) -> tuple[str, int]:
    """按映射解析真实上游；未映射时原样返回。"""
    mapped = host_map.get(host)
    if mapped is None:
        return host, port
    upstream_host, mapped_port = parse_host_port(mapped, default_port=port)
    return upstream_host, mapped_port if mapped_port is not None else port


def _parse_head(head: bytes) -> tuple[str, str, str, list[str]] | None:
    try:
        text = head.decode("iso-8859-1")
    except UnicodeDecodeError:
        return None
    lines = text.split("\r\n")
    if not lines or not lines[0]:
        return None
    parts = lines[0].split(" ")
    if len(parts) != 3:
        return None
    method, target, version = parts
    if not method or not method.isalpha() or not target or not version.startswith("HTTP/"):
        return None
    return method, target, version, [line for line in lines[1:] if line]


async def _send_error(writer: asyncio.StreamWriter, status: str, message: str) -> None:
    payload = message.encode("utf-8")
    head = (
        f"HTTP/1.1 {status}\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n"
        f"Content-Length: {len(payload)}\r\n"
        "Connection: close\r\n\r\n"
    ).encode("ascii")
    with contextlib.suppress(Exception):
        writer.write(head + payload)
        await writer.drain()


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            chunk = await reader.read(_READ_CHUNK)
            if not chunk:
                break
            writer.write(chunk)
            await writer.drain()
    except (ConnectionError, OSError, asyncio.CancelledError):
        return
    with contextlib.suppress(Exception):
        if writer.can_write_eof():
            writer.write_eof()


async def _pump_bidirectional(
    client_reader: asyncio.StreamReader,
    client_writer: asyncio.StreamWriter,
    upstream_reader: asyncio.StreamReader,
    upstream_writer: asyncio.StreamWriter,
) -> None:
    upstream_to_client = asyncio.create_task(_pipe(upstream_reader, client_writer))
    client_to_upstream = asyncio.create_task(_pipe(client_reader, upstream_writer))
    tasks = (upstream_to_client, client_to_upstream)
    try:
        _done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()


def _filter_request_headers(headers: Sequence[str]) -> list[str]:
    filtered: list[str] = []
    for line in headers:
        name = line.split(":", 1)[0].strip().lower()
        if name in _HOP_BY_HOP_HEADERS:
            continue
        filtered.append(line)
    return filtered


async def _handle_client(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    *,
    allowlist: Allowlist,
    host_map: Mapping[str, str],
    connect_timeout_s: float,
) -> None:
    upstream_writer: asyncio.StreamWriter | None = None
    try:
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=connect_timeout_s)
        except (TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError):
            return
        except Exception:
            return
        if len(head) > _MAX_HEAD_BYTES:
            await _send_error(writer, "400 Bad Request", "bad proxy request\n")
            return
        parsed = _parse_head(head)
        if parsed is None:
            await _send_error(writer, "400 Bad Request", "bad proxy request\n")
            return
        method, target, version, headers = parsed

        if method.upper() == "CONNECT":
            try:
                host, port = parse_host_port(target, default_port=443)
            except AllowlistError:
                await _send_error(writer, "400 Bad Request", "bad proxy request\n")
                return
            if port is None or not allowlist.allows(host, port):
                await _send_error(writer, "403 Forbidden", "blocked by sandbox egress allowlist\n")
                return
            upstream_host, upstream_port = resolve_upstream(host, port, host_map)
            try:
                upstream_reader, upstream_writer = await asyncio.wait_for(
                    asyncio.open_connection(upstream_host, upstream_port), timeout=connect_timeout_s
                )
            except (TimeoutError, OSError, AllowlistError):
                await _send_error(writer, "502 Bad Gateway", "upstream connect failed\n")
                return
            with contextlib.suppress(Exception):
                writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                await writer.drain()
            await _pump_bidirectional(reader, writer, upstream_reader, upstream_writer)
            return

        url = urlsplit(target)
        if url.scheme.lower() != "http":
            await _send_error(writer, "400 Bad Request", "bad proxy request\n")
            return
        try:
            if url.hostname is None:
                raise AllowlistError("缺少 host")
            host = normalize_host(url.hostname)
            port = url.port or 80
        except (AllowlistError, ValueError):
            await _send_error(writer, "400 Bad Request", "bad proxy request\n")
            return
        if not allowlist.allows(host, port):
            await _send_error(writer, "403 Forbidden", "blocked by sandbox egress allowlist\n")
            return
        origin_form = url.path or "/"
        if url.query:
            origin_form = f"{origin_form}?{url.query}"
        upstream_host, upstream_port = resolve_upstream(host, port, host_map)
        try:
            upstream_reader, upstream_writer = await asyncio.wait_for(
                asyncio.open_connection(upstream_host, upstream_port), timeout=connect_timeout_s
            )
        except (TimeoutError, OSError, AllowlistError):
            await _send_error(writer, "502 Bad Gateway", "upstream connect failed\n")
            return

        filtered = _filter_request_headers(headers)
        has_host = any(line.split(":", 1)[0].strip().lower() == "host" for line in filtered)
        if not has_host:
            filtered.insert(0, f"Host: {host}" if port == 80 else f"Host: {host}:{port}")
        request = (
            f"{method} {origin_form} {version}\r\n" + "\r\n".join(filtered) + "\r\nConnection: close\r\n\r\n"
        )
        with contextlib.suppress(Exception):
            upstream_writer.write(request.encode("iso-8859-1", errors="replace"))
            await upstream_writer.drain()
        await _pump_bidirectional(reader, writer, upstream_reader, upstream_writer)
    finally:
        if upstream_writer is not None:
            with contextlib.suppress(Exception):
                upstream_writer.close()
            with contextlib.suppress(Exception):
                await upstream_writer.wait_closed()
        with contextlib.suppress(Exception):
            writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()


async def start_proxy_server(
    *,
    allow_rules: Sequence[AllowRule],
    host_map: Mapping[str, str] | None = None,
    listen_host: str = DEFAULT_LISTEN_HOST,
    listen_port: int = DEFAULT_PROXY_PORT,
    connect_timeout_s: float = 10.0,
) -> asyncio.Server:
    """启动代理服务器（供 CLI 与单元测试复用）。"""
    allowlist = Allowlist(allow_rules)
    if not allowlist:
        raise AllowlistError("白名单为空")
    mapping = dict(host_map or {})
    handler = partial(
        _handle_client,
        allowlist=allowlist,
        host_map=mapping,
        connect_timeout_s=connect_timeout_s,
    )
    return await asyncio.start_server(handler, listen_host, listen_port, reuse_address=True)


async def _serve_forever(
    *,
    allow_rules: Sequence[AllowRule],
    host_map: Mapping[str, str],
    listen_host: str,
    listen_port: int,
    connect_timeout_s: float,
) -> None:
    server = await start_proxy_server(
        allow_rules=allow_rules,
        host_map=host_map,
        listen_host=listen_host,
        listen_port=listen_port,
        connect_timeout_s=connect_timeout_s,
    )
    if listen_port == 0:
        bound = server.sockets[0].getsockname()[1] if server.sockets else 0
        print(f"egress-proxy listening on {listen_host}:{bound}", flush=True)
    async with server:
        await server.serve_forever()


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="TraceProof sandbox egress allowlist proxy")
    parser.add_argument("--listen-host", default=DEFAULT_LISTEN_HOST)
    parser.add_argument("--listen-port", type=int, default=DEFAULT_PROXY_PORT)
    parser.add_argument(
        "--allow",
        action="append",
        default=[],
        help="白名单条目 host[:port]，可重复或用逗号分隔",
    )
    parser.add_argument(
        "--map",
        action="append",
        default=[],
        help="主机映射 logical=upstream[:port]，可重复",
    )
    parser.add_argument("--connect-timeout-s", type=float, default=10.0)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    if not 0 <= args.listen_port <= 65535:
        parser.error("--listen-port 需在 0..65535")
    if args.connect_timeout_s <= 0:
        parser.error("--connect-timeout-s 必须大于 0")
    try:
        rules = parse_allow_entries(args.allow)
        host_map = parse_host_map(args.map)
    except AllowlistError as exc:
        print(f"配置错误：{exc}", file=sys.stderr)
        return 2
    try:
        asyncio.run(
            _serve_forever(
                allow_rules=rules,
                host_map=host_map,
                listen_host=args.listen_host,
                listen_port=args.listen_port,
                connect_timeout_s=args.connect_timeout_s,
            )
        )
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

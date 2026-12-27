"""MS5 Wave 5.1（G5-1 / V8）：沙箱白名单代理的单元测试（不依赖 Docker）。"""

from __future__ import annotations

import asyncio
import contextlib
import socket
from collections.abc import Awaitable

import pytest

from traceproof.runners.sandbox_proxy import (
    Allowlist,
    AllowlistError,
    AllowRule,
    format_allow_rules,
    main,
    normalize_host,
    parse_allow_entries,
    parse_host_map,
    parse_host_port,
    resolve_upstream,
    start_proxy_server,
)


def _run(coro: Awaitable[None]) -> None:
    asyncio.run(coro)


def _unused_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


async def _send_raw(port: int, payload: bytes) -> bytes:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        writer.write(payload)
        await writer.drain()
        return await asyncio.wait_for(reader.read(), timeout=5)
    finally:
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()


def test_parse_allow_entries_and_format() -> None:
    rules = parse_allow_entries(["Demo-SUT", "Example.COM:443, demo-sut.", "api.test:8080"])
    assert rules == (
        AllowRule("demo-sut", None),
        AllowRule("example.com", 443),
        AllowRule("api.test", 8080),
    )
    assert format_allow_rules(rules) == ("demo-sut", "example.com:443", "api.test:8080")
    assert parse_allow_entries([" a.test , b.test:8443 "]) == (
        AllowRule("a.test", None),
        AllowRule("b.test", 8443),
    )
    for bad in (
        [],
        [""],
        ["example.com:*"],
        ["example.com:0"],
        ["example.com:70000"],
        ["example.com:abc"],
        ["bad host"],
        ["example..com"],
        ["-bad.example"],
        ["bad-.example"],
        ["[::1]:80"],
        ["example.com/evil"],
    ):
        with pytest.raises(AllowlistError):
            parse_allow_entries(bad)


def test_parse_host_port_and_normalize_host() -> None:
    assert parse_host_port("Example.COM.", default_port=None) == ("example.com", None)
    assert parse_host_port("example.com:443", default_port=None) == ("example.com", 443)
    assert parse_host_port("example.com", default_port=80) == ("example.com", 80)
    assert normalize_host("Demo-SUT") == "demo-sut"
    for bad in ("", " ", "bad host", "bad_host", "example..com", "-x.test", "x-.test", "a" * 260):
        with pytest.raises(AllowlistError):
            normalize_host(bad)
    for bad in ("", "example.com:", "example.com:0", "example.com:70000", ":443", "host:1:2"):
        with pytest.raises(AllowlistError):
            parse_host_port(bad, default_port=None)


def test_allowlist_matches_host_and_optional_port() -> None:
    allowlist = Allowlist([AllowRule("allowed.test"), AllowRule("secure.test", 443)])
    assert allowlist.allows("allowed.test", 80)
    assert allowlist.allows("allowed.test", 8080)
    assert allowlist.allows("secure.test", 443)
    assert not allowlist.allows("secure.test", 80)
    assert not allowlist.allows("secure.test", 8443)
    assert not allowlist.allows("other.test", 443)
    assert not allowlist.allows("sub.allowed.test", 80)
    assert bool(allowlist) is True
    assert bool(Allowlist([])) is False


def test_parse_host_map_and_resolve_upstream() -> None:
    mapping = parse_host_map(
        ["demo-sut=Host.Docker.Internal:8790", "api.test=10.0.0.5", "plain.test=upstream.test:8080"]
    )
    assert mapping == {
        "demo-sut": "host.docker.internal:8790",
        "api.test": "10.0.0.5",
        "plain.test": "upstream.test:8080",
    }
    assert resolve_upstream("demo-sut", 8080, mapping) == ("host.docker.internal", 8790)
    assert resolve_upstream("api.test", 8080, mapping) == ("10.0.0.5", 8080)
    assert resolve_upstream("unmapped.test", 9000, mapping) == ("unmapped.test", 9000)
    for bad in (["demo-sut"], ["demo-sut="], ["=host:80"], ["bad host=127.0.0.1:80"], ["demo-sut=bad host"]):
        with pytest.raises(AllowlistError):
            parse_host_map(bad)


def test_proxy_blocks_non_allowlisted_http_and_connect() -> None:
    closed_port = _unused_tcp_port()

    async def scenario() -> None:
        server = await start_proxy_server(
            allow_rules=parse_allow_entries(["secure.test:443"]),
            host_map={"secure.test": f"127.0.0.1:{closed_port}"},
            listen_host="127.0.0.1",
            listen_port=0,
        )
        port = int(server.sockets[0].getsockname()[1])
        async with server:
            blocked_http = await _send_raw(
                port,
                b"GET http://blocked.test/ HTTP/1.1\r\nHost: blocked.test\r\n\r\n",
            )
            assert blocked_http.startswith(b"HTTP/1.1 403 Forbidden")
            assert b"blocked by sandbox egress allowlist" in blocked_http

            blocked_connect = await _send_raw(
                port,
                b"CONNECT blocked.test:443 HTTP/1.1\r\nHost: blocked.test:443\r\n\r\n",
            )
            assert blocked_connect.startswith(b"HTTP/1.1 403 Forbidden")

            wrong_port = await _send_raw(
                port,
                b"CONNECT secure.test:444 HTTP/1.1\r\nHost: secure.test:444\r\n\r\n",
            )
            assert wrong_port.startswith(b"HTTP/1.1 403 Forbidden")

            bad_request = await _send_raw(port, b"GET /origin-form HTTP/1.1\r\nHost: x\r\n\r\n")
            assert bad_request.startswith(b"HTTP/1.1 400 Bad Request")

            upstream_down = await _send_raw(
                port,
                b"CONNECT secure.test:443 HTTP/1.1\r\nHost: secure.test:443\r\n\r\n",
            )
            assert upstream_down.startswith(b"HTTP/1.1 502 Bad Gateway")
            assert b"upstream connect failed" in upstream_down

    _run(scenario())


def test_proxy_forwards_allowlisted_http_through_host_map() -> None:
    async def scenario() -> None:
        captured: list[bytes] = []

        async def upstream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                raw = await reader.readuntil(b"\r\n\r\n")
                captured.append(raw)
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 4\r\nConnection: close\r\n\r\npong")
                await writer.drain()
            finally:
                writer.close()
                with contextlib.suppress(Exception):
                    await writer.wait_closed()

        upstream_server = await asyncio.start_server(upstream, "127.0.0.1", 0)
        upstream_port = int(upstream_server.sockets[0].getsockname()[1])
        proxy_server = await start_proxy_server(
            allow_rules=parse_allow_entries(["allowed.test"]),
            host_map={"allowed.test": f"127.0.0.1:{upstream_port}"},
            listen_host="127.0.0.1",
            listen_port=0,
        )
        proxy_port = int(proxy_server.sockets[0].getsockname()[1])
        async with upstream_server, proxy_server:
            data = await _send_raw(
                proxy_port,
                (
                    b"GET http://allowed.test:8080/hello?x=1 HTTP/1.1\r\n"
                    b"Host: allowed.test:8080\r\n"
                    b"X-Test: yes\r\n"
                    b"Proxy-Connection: keep-alive\r\n"
                    b"\r\n"
                ),
            )
        assert data.startswith(b"HTTP/1.1 200 OK")
        assert data.endswith(b"pong")
        assert len(captured) == 1
        head = captured[0].decode("iso-8859-1")
        assert head.startswith("GET /hello?x=1 HTTP/1.1\r\n")
        assert "Host: allowed.test:8080\r\n" in head
        assert "X-Test: yes\r\n" in head
        assert "Proxy-Connection" not in head
        assert "Connection: close\r\n" in head

    _run(scenario())


def test_proxy_connect_tunnel_pipes_bytes_for_allowlisted_host() -> None:
    async def scenario() -> None:
        async def echo(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                data = await reader.read(1024)
                if data:
                    writer.write(b"echo:" + data)
                    await writer.drain()
            finally:
                writer.close()
                with contextlib.suppress(Exception):
                    await writer.wait_closed()

        echo_server = await asyncio.start_server(echo, "127.0.0.1", 0)
        echo_port = int(echo_server.sockets[0].getsockname()[1])
        proxy_server = await start_proxy_server(
            allow_rules=parse_allow_entries(["tunnel.test:443"]),
            host_map={"tunnel.test": f"127.0.0.1:{echo_port}"},
            listen_host="127.0.0.1",
            listen_port=0,
        )
        proxy_port = int(proxy_server.sockets[0].getsockname()[1])
        async with echo_server, proxy_server:
            reader, writer = await asyncio.open_connection("127.0.0.1", proxy_port)
            try:
                writer.write(b"CONNECT tunnel.test:443 HTTP/1.1\r\nHost: tunnel.test:443\r\n\r\n")
                await writer.drain()
                head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=5)
                assert head == b"HTTP/1.1 200 Connection Established\r\n\r\n"
                writer.write(b"ping")
                await writer.drain()
                payload = await asyncio.wait_for(reader.read(), timeout=5)
                assert payload == b"echo:ping"
            finally:
                writer.close()
                with contextlib.suppress(Exception):
                    await writer.wait_closed()

    _run(scenario())


def test_cli_rejects_invalid_allow_entry(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--allow", "bad host"]) == 2
    captured = capsys.readouterr()
    assert "配置错误" in captured.err
    with pytest.raises(SystemExit) as excinfo:
        main(["--listen-port", "70000", "--allow", "demo-sut"])
    assert excinfo.value.code == 2

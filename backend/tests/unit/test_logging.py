"""G0-2 结构化 JSON 日志：trace_id、附加字段、stderr 输出。"""

from __future__ import annotations

import io
import json
import logging

import pytest

from traceproof.logging import (
    JsonFormatter,
    configure_logging,
    get_logger,
    get_trace_id,
    parse_level,
    set_trace_id,
)


@pytest.fixture(autouse=True)
def _reset_trace_id():
    """每个用例后清空 trace_id，避免污染同进程后续的 API 错误信封测试。"""
    yield
    set_trace_id("-")


def test_formatter_outputs_single_json_line_with_trace_and_extras() -> None:
    set_trace_id("tr_abc123")
    record = logging.LogRecord("traceproof.test", logging.WARNING, __file__, 10, "hello %s", ("world",), None)
    record.task_id = "TASK-261228-001"
    payload = json.loads(JsonFormatter().format(record))

    assert payload["level"] == "WARNING"
    assert payload["logger"] == "traceproof.test"
    assert payload["event"] == "hello world"
    assert payload["trace_id"] == "tr_abc123"
    assert payload["task_id"] == "TASK-261228-001"
    assert payload["ts"].endswith("Z")
    assert "T" in payload["ts"]
    # 标准 LogRecord 字段不外泄
    for key in ("args", "msg", "levelno", "pathname", "message"):
        assert key not in payload


def test_configure_logging_writes_json_lines_to_stream() -> None:
    buffer = io.StringIO()
    try:
        set_trace_id("tr_stream")
        configure_logging("INFO", stream=buffer)
        log = get_logger("cli")
        log.info("server.starting host=%s port=%s", "127.0.0.1", 8765, extra={"run_id": "run_1"})

        lines = [line for line in buffer.getvalue().splitlines() if line.strip()]
        assert len(lines) == 1
        data = json.loads(lines[0])
        assert data["event"] == "server.starting host=127.0.0.1 port=8765"
        assert data["trace_id"] == "tr_stream"
        assert data["run_id"] == "run_1"
        assert data["level"] == "INFO"
    finally:
        configure_logging("INFO")


def test_configure_logging_filters_below_level() -> None:
    buffer = io.StringIO()
    try:
        configure_logging("WARNING", stream=buffer)
        log = get_logger("cli")
        log.info("hidden")
        log.warning("shown")
        lines = [line for line in buffer.getvalue().splitlines() if line.strip()]
        assert len(lines) == 1
        assert json.loads(lines[0])["event"] == "shown"
    finally:
        configure_logging("INFO")


def test_get_logger_namespaced() -> None:
    assert get_logger().name == "traceproof"
    assert get_logger("traceproof.cli").name == "traceproof.cli"
    assert get_logger("cli").name == "traceproof.cli"


def test_parse_level() -> None:
    assert parse_level("debug") == logging.DEBUG
    assert parse_level("WARNING") == logging.WARNING
    with pytest.raises(ValueError, match="未知日志级别"):
        parse_level("LOUD")


def test_get_trace_id_default_is_dash() -> None:
    assert get_trace_id() == "-" or get_trace_id().startswith("tr_")

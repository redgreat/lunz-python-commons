"""lunz-logging 单元测试。"""

from __future__ import annotations

import json
import logging

from lunz.core import context
from lunz.logging import JsonFormatter, configure_logging, sanitize_url, stop_logging


def make_record(message: str, **kwargs) -> logging.LogRecord:
    record = logging.LogRecord("test.logger", logging.INFO, __file__, 10, message, None, None)
    for key, value in kwargs.items():
        setattr(record, key, value)
    return record


def test_json_formatter_injects_context() -> None:
    context.set_request_id("r-42")
    context.set_staff_id("ST0000000001")
    try:
        formatter = JsonFormatter(service="svc", environment="test")
        payload = json.loads(formatter.format(make_record("hello")))
        assert payload["message"] == "hello"
        assert payload["service"] == "svc"
        assert payload["request_id"] == "r-42"
        assert payload["staff_id"] == "ST0000000001"
        assert payload["level"] == "INFO"
    finally:
        context.set_request_id(None)
        context.set_staff_id(None)


def test_json_formatter_redacts_secrets() -> None:
    formatter = JsonFormatter()
    payload = json.loads(formatter.format(make_record("key sk-abcdefghijklmnop leaked")))
    assert "sk-abcdefghijklmnop" not in payload["message"]
    assert "***sk***" in payload["message"]


def test_json_formatter_extra_fields() -> None:
    formatter = JsonFormatter()
    payload = json.loads(formatter.format(make_record("m", extra_fields={"channel_id": "CH0000000001"})))
    assert payload["channel_id"] == "CH0000000001"


def test_configure_logging_runs(caplog) -> None:
    configure_logging(level="INFO", service="svc", non_blocking=True)
    try:
        logging.getLogger("x").info("hello-world")
        # 队列处理器异步落地，只验证不抛错
    finally:
        stop_logging()


def test_configure_blocking(capsys) -> None:
    configure_logging(level="INFO", non_blocking=False)
    logging.getLogger("x").info("direct-message")
    assert "direct-message" in capsys.readouterr().out


def test_sanitize_url() -> None:
    url = "https://up.example.com/v1/chat?api_key=abcd1234&model=gpt"
    out = sanitize_url(url)
    assert "api_key=REDACTED" in out
    assert "model=gpt" in out
    assert "abcd1234" not in out

"""The log lines: the request ID of ResolveOps, times and results, and nothing private."""

import json
import logging
from collections.abc import Iterator
from typing import Any

import pytest
from starlette.testclient import TestClient

from commerce.logs import JsonFormatter
from conftest import SECRET, rpc, token

ID = "req_0123456789abcdef01234567"


@pytest.fixture
def lines() -> Iterator[list[dict[str, Any]]]:
    seen: list[dict[str, Any]] = []

    class Keep(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            seen.append(json.loads(JsonFormatter().format(record)))

    handler = Keep()
    logging.getLogger("commerce").addHandler(handler)
    yield seen
    logging.getLogger("commerce").removeHandler(handler)


def ask(service: TestClient, bearer: str | None, request_id: str) -> int:
    service.headers["X-Request-ID"] = request_id
    try:
        arguments = {"order_id": "NS-1001"}
        reply = rpc(service, bearer, "tools/call", name="get_order", arguments=arguments)
        status: int = reply.status_code
        return status
    finally:
        del service.headers["X-Request-ID"]


def test_a_tool_call_and_its_request_have_the_same_id(
    service: TestClient, lines: list[dict[str, Any]]
) -> None:
    assert ask(service, token(), ID) == 200
    call, request = lines
    assert (call["message"], request["message"]) == ("tool call", "request")
    assert call["request_id"] == request["request_id"] == ID
    assert (call["tool"], call["outcome"], call["org_id"]) == (
        "get_order",
        "answered",
        "org_northstar",
    )
    assert call["duration_ms"] >= 0 and request["status"] == 200
    text = json.dumps(lines)
    assert "NS-1001" not in text and "in_transit" not in text and SECRET not in text


def test_a_refused_request_is_logged_with_its_id(
    service: TestClient, lines: list[dict[str, Any]]
) -> None:
    bad = token("another-secret-0123456789-0123456789")
    assert ask(service, bad, ID) == 401
    [line] = lines
    assert (line["level"], line["status"], line["request_id"]) == ("warning", 401, ID)
    assert bad not in json.dumps(line)


def test_an_organization_without_a_grant_is_logged_as_denied(
    service: TestClient, lines: list[dict[str, Any]]
) -> None:
    ask(service, token(org_id="org_other"), ID)
    assert (lines[0]["outcome"], lines[0]["level"]) == ("access_denied", "warning")


@pytest.mark.parametrize("forged", ["", "abc", ID + "0", ID + " level=error", ID.upper()])
def test_an_id_in_another_form_is_not_written(
    service: TestClient, lines: list[dict[str, Any]], forged: str
) -> None:
    assert ask(service, token(), forged) == 200
    assert all("request_id" not in line for line in lines)


def test_the_health_check_is_not_logged(service: TestClient, lines: list[dict[str, Any]]) -> None:
    service.get("/healthz")
    assert lines == []

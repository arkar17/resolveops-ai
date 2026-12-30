"""One ID through both services, log lines, metrics, and a clear message for each failure."""

import json
import logging
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler
from typing import Any

import pytest
from fastapi.testclient import TestClient

from commerce_service import SECRET, commerce, free_port
from conftest import ORIGIN, SignIn, settings_for
from resolveops_api.commerce import CommerceClient
from resolveops_api.main import create_app
from resolveops_api.observability import REGISTRY, JsonFormatter
from test_investigations import investigate_case, new_case
from test_records import drip, fake_service, send

QUESTION = "A private sentence of the customer"


@pytest.fixture
def lines() -> Iterator[list[dict[str, Any]]]:
    """What the API would print, also from its worker threads."""
    seen: list[dict[str, Any]] = []

    class Keep(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            seen.append(json.loads(JsonFormatter().format(record)))

    handler = Keep()
    logging.getLogger("resolveops").addHandler(handler)
    yield seen
    logging.getLogger("resolveops").removeHandler(handler)


def use(client: TestClient, url: str, secret: str = SECRET, timeout: float = 0.5) -> None:
    client.app.state.record_tools = CommerceClient(url, secret, timeout).for_organization  # type: ignore[attr-defined]


def count(name: str, **labels: str) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


def test_one_id_connects_the_response_the_logs_the_audit_trail_and_the_other_service(
    sign_in: SignIn, lines: list[dict[str, Any]]
) -> None:
    agent = sign_in("usr_agent_01")
    case_id = new_case(agent, "NS-1001")
    lines.clear()
    received: list[str | None] = []

    def answer(handler: BaseHTTPRequestHandler) -> None:
        received.append(handler.headers["X-Request-ID"])
        send(handler, 500, b"{}")

    with fake_service(answer) as url:
        use(agent, url)
        response = agent.post(
            f"/api/cases/{case_id}/investigations", headers={"X-Request-ID": "req_forged"}
        )
    request_id = response.headers["x-request-id"]
    assert response.status_code == 201 and request_id != "req_forged"
    assert len(received) == 3 and set(received) == {request_id}
    assert [line["message"] for line in lines] == ["tool call"] * 3 + ["investigation", "request"]
    assert {line["request_id"] for line in lines} == {request_id}
    events = agent.get(f"/api/cases/{case_id}/audit-events").json()["items"]
    assert events[0]["event_type"] == "investigation.completed"
    assert events[0]["request_id"] == request_id


def test_the_logs_have_times_and_results_and_nothing_private(
    sign_in: SignIn, lines: list[dict[str, Any]]
) -> None:
    agent = sign_in("usr_agent_01")
    created = agent.post(
        "/api/cases", json={"order_id": "NS-1002", "customer_question": QUESTION}
    ).json()
    investigate_case(agent, created["case_id"])
    investigation = next(line for line in lines if line["message"] == "investigation")
    assert (investigation["purpose"], investigation["result"], investigation["reason"]) == (
        "investigate",
        "not_eligible",
        "on_hold",
    )
    assert investigation["duration_ms"] >= investigation["records_ms"] > 0
    calls = [line for line in lines if line["message"] == "tool call"]
    assert [c["tool"] for c in calls[-3:]] == ["get_order", "get_payment", "get_delivery_events"]
    assert all(c["outcome"] == "found" and c["duration_ms"] > 0 for c in calls)
    text = json.dumps(lines)
    for private in (QUESTION, "NS-1002", "authorized", SECRET, "eyJ", "Avery"):
        assert private not in text


def test_a_refused_request_says_why_in_the_log(
    sign_in: SignIn, lines: list[dict[str, Any]]
) -> None:
    reviewer = sign_in("usr_reviewer_01")
    assert investigate_case(reviewer, "case_0001").status_code == 403
    assert reviewer.post("/api/cases", headers={"Origin": "http://evil.example"}).status_code == 403
    refused = [line["error"] for line in lines if line.get("status") == 403]
    assert refused == ["permission_denied", "origin_not_allowed"]


FAILURES = {
    "timeout": ("did not answer in time", "records_timeout"),
    "unreachable": ("could not be read", "records_unavailable"),
    "access_denied": ("refused access", "records_access_denied"),
    "tool_error": ("could not be read", "records_unavailable"),
    "not_configured": ("is not connected", "records_access_denied"),
    "invalid_answer": ("cannot understand", "records_unavailable"),
}


@pytest.mark.parametrize("failure", FAILURES)
def test_each_failure_has_its_own_message_and_metric_and_permits_nothing(
    sign_in: SignIn, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    agent = sign_in("usr_agent_01")
    case_id = new_case(agent, "NS-1001")
    before = count("resolveops_tool_failures_total", tool="get_order", failure=failure)
    timed = {"purpose": "investigate", "result": "undetermined"}
    runs = count("resolveops_investigation_duration_seconds_count", **timed)

    def check() -> None:
        run = investigate_case(agent, case_id).json()
        assert (run["result"], run["reason"]) == ("undetermined", "source_unavailable")
        assert (run["findings"], run["draft_summary"]) == ([], None)
        assert len(run["gaps"]) == 3
        assert all(FAILURES[failure][0] in gap["description"] for gap in run["gaps"])
        if failure != "invalid_answer":
            assert all("does not mean" in gap["description"] for gap in run["gaps"])
        body = {"order_id": "NS-1001", "customer_question": "?"}
        refused = agent.post("/api/cases", json=body)
        assert (refused.status_code, refused.json()["error"]["code"]) == (503, FAILURES[failure][1])

    if failure == "timeout":
        with fake_service(drip) as url:
            use(agent, url, timeout=0.2)
            check()
    elif failure == "tool_error":
        with fake_service(lambda h: send(h, 500, b"{}")) as url:
            use(agent, url)
            check()
    elif failure == "invalid_answer":
        monkeypatch.setattr(CommerceClient, "call", lambda *_: {"status": "maybe"})
        check()
    else:
        if failure == "unreachable":
            use(agent, f"http://127.0.0.1:{free_port()}/mcp")
        elif failure == "access_denied":
            use(agent, commerce().url, secret="another-secret-0123456789-0123456789", timeout=10)
        else:
            use(agent, commerce().url, secret="")
            agent.app.state.record_tools = CommerceClient(None, None, 1).for_organization  # type: ignore[attr-defined]
        check()
    # One investigation and one new case asked for the order.
    after = count("resolveops_tool_failures_total", tool="get_order", failure=failure)
    assert after - before == 2
    assert count("resolveops_investigation_duration_seconds_count", **timed) - runs == 1


def test_a_missing_record_is_an_answer_and_no_failure(sign_in: SignIn) -> None:
    agent = sign_in("usr_agent_01")
    found = {"tool": "get_order", "outcome": "not_found"}
    before = count("resolveops_tool_call_duration_seconds_count", **found)
    failures = sum(s.value for m in REGISTRY.collect() for s in m.samples if "failures" in s.name)
    body = {"order_id": "ZZ-9999", "customer_question": "?"}
    assert agent.post("/api/cases", json=body).status_code == 422
    assert count("resolveops_tool_call_duration_seconds_count", **found) - before == 1
    now = sum(s.value for m in REGISTRY.collect() for s in m.samples if "failures" in s.name)
    assert now == failures


def test_metrics_are_off_by_default_and_name_no_organization_or_person(database: str) -> None:
    with TestClient(create_app(settings_for(database)), headers={"Origin": ORIGIN}) as client:
        assert client.get("/metrics").status_code == 404
    app = create_app(settings_for(database, metrics_enabled=True))
    with TestClient(app, headers={"Origin": ORIGIN}) as client:
        client.post("/api/dev-auth/sign-in", json={"user_id": "usr_agent_01"})
        investigate_case(client, new_case(client, "NS-1001"))
        shown = client.get("/metrics")
        assert "/metrics" not in client.get("/openapi.json").text
    assert shown.status_code == 200 and shown.headers["content-type"].startswith("text/plain")
    assert "resolveops_investigation_duration_seconds_bucket" in shown.text
    assert "resolveops_tool_call_duration_seconds_count" in shown.text
    for private in ("org_", "usr_", "case_", "NS-", "northstar"):
        assert private not in shown.text

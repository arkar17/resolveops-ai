"""The connection to the commerce service: whose records, bad credentials, outages, odd answers."""

import json
import logging
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import jwt
import psycopg
import pytest
from pydantic import SecretStr, ValidationError

from commerce_service import SECRET, commerce, free_port
from conftest import SignIn, app_url, settings_for
from resolveops_api.commerce import CommerceClient, CommerceRecords
from resolveops_api.records import (
    EventType,
    Failure,
    FulfilmentStatus,
    Lookup,
    LookupStatus,
    PaymentStatus,
    RecordTools,
)
from test_investigations import investigate_case, new_case, tools_for

NORTHSTAR, HARBORLIGHT = "org_northstar", "org_harborlight"


def statuses(tools: RecordTools, order_id: str = "NS-1001") -> set[LookupStatus]:
    return {
        tools.order(order_id).status,
        tools.payment(order_id).status,
        tools.delivery_events(order_id).status,
    }


def test_records_are_typed_and_events_are_in_order() -> None:
    tools = tools_for(NORTHSTAR)
    order, payment = tools.order("NS-1003").record, tools.payment("NS-1002").record
    events = tools.delivery_events("NS-1003").record
    assert order and (order.org_id, order.status) == (NORTHSTAR, FulfilmentStatus.IN_TRANSIT)
    assert payment and payment.status == PaymentStatus.AUTHORIZED and not payment.status_reason
    assert events and [e.event_id for e in events] == [f"dev_1003_{n}" for n in range(1, 6)]
    assert events[3].type == EventType.DELIVERED and events[3].occurred_at.tzinfo is not None


def test_no_events_is_an_answer_and_a_missing_order_is_not_found() -> None:
    tools = tools_for(NORTHSTAR)
    assert tools.delivery_events("NS-1002") == Lookup(LookupStatus.FOUND, ())
    assert statuses(tools, "NS-9999") == {LookupStatus.NOT_FOUND}


def test_another_organization_gets_not_found() -> None:
    assert statuses(tools_for(HARBORLIGHT), "NS-1001") == {LookupStatus.NOT_FOUND}
    assert statuses(tools_for(NORTHSTAR), "HL-2001") == {LookupStatus.NOT_FOUND}
    assert tools_for(HARBORLIGHT).order("HL-2001").status == LookupStatus.FOUND


def test_the_same_order_number_in_two_organizations() -> None:
    db = commerce().db
    db.execute(
        "INSERT INTO orders VALUES ('org_harborlight', 'NS-1001', now(), '2026-01-05',"
        " 'delivered', now())"
    )
    try:
        for org_id, status in ((NORTHSTAR, "in_transit"), (HARBORLIGHT, "delivered")):
            order = tools_for(org_id).order("NS-1001").record
            assert order and (order.org_id, order.status) == (org_id, status)
    finally:
        db.execute("DELETE FROM orders WHERE (org_id, order_id) = ('org_harborlight', 'NS-1001')")


@pytest.mark.parametrize(
    ("org_id", "secret"),
    [
        (NORTHSTAR, "another-secret-0123456789-0123456789"),
        ("org_that_is_not_granted", SECRET),
        ("", SECRET),
        (NORTHSTAR, None),
    ],
)
def test_bad_credentials_are_never_reported_as_no_record(
    org_id: str, secret: str | None, caplog: pytest.LogCaptureFixture
) -> None:
    tools = CommerceClient(commerce().url, secret, 10).for_organization(org_id)
    assert statuses(tools) == {LookupStatus.UNAVAILABLE}
    # The log says that something is wrong, without the secret or the token.
    cause = "not_configured" if secret is None else "access_denied"
    assert [r.fields["failure"] for r in caplog.records] == [cause] * 3  # type: ignore[attr-defined]
    assert {r.levelname for r in caplog.records} == {"ERROR"}
    assert SECRET not in caplog.text and "eyJ" not in caplog.text


def test_an_unknown_value_is_invalid() -> None:
    db = commerce().db
    db.execute(
        "INSERT INTO delivery_events VALUES ('org_northstar', 'dev_odd', 'NS-1002',"
        " 'teleported', now(), now(), NULL, NULL)"
    )
    try:
        assert tools_for(NORTHSTAR).delivery_events("NS-1002").status == LookupStatus.INVALID
    finally:
        db.execute("DELETE FROM delivery_events WHERE event_id = 'dev_odd'")


# What a broken or replaced service could send.

ORDER = {
    "org_id": NORTHSTAR,
    "order_id": "NS-1001",
    "promised_delivery_date": "2026-03-06",
    "fulfilment_status": "in_transit",
}


@pytest.mark.parametrize(
    ("answer", "status"),
    [
        ({"status": "found", "order": ORDER}, LookupStatus.FOUND),
        ({"status": "not_found"}, LookupStatus.NOT_FOUND),
        ({"status": "found", "order": ORDER | {"org_id": HARBORLIGHT}}, LookupStatus.INVALID),
        ({"status": "found", "order": ORDER | {"order_id": "NS-1002"}}, LookupStatus.INVALID),
        ({"status": "found", "order": None}, LookupStatus.INVALID),
        ({"status": "found"}, LookupStatus.INVALID),
        ({"status": "maybe"}, LookupStatus.INVALID),
        ({}, LookupStatus.INVALID),
    ],
)
def test_every_answer_is_checked(
    monkeypatch: pytest.MonkeyPatch, answer: dict[str, Any], status: LookupStatus
) -> None:
    monkeypatch.setattr(CommerceClient, "call", lambda *_: answer)
    assert tools_for(NORTHSTAR).order("NS-1001").status == status


def test_events_that_are_missing_from_the_answer_are_not_no_events(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(CommerceClient, "call", lambda *_: {"status": "found"})
    assert tools_for(NORTHSTAR).delivery_events("NS-1001").status == LookupStatus.INVALID


@contextmanager
def fake_service(answer: Callable[[BaseHTTPRequestHandler], None]) -> Iterator[str]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            answer(self)

        do_GET = do_DELETE = do_POST

        def log_message(self, *_: object) -> None: ...

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/mcp"
    finally:
        server.shutdown()
        server.server_close()


def send(handler: BaseHTTPRequestHandler, status: int, body: bytes) -> None:
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def drip(handler: BaseHTTPRequestHandler) -> None:
    """Always sends something, so a limit for one read would never end this."""
    handler.send_response(200)
    handler.send_header("Content-Type", "application/json")
    handler.end_headers()
    try:
        for _ in range(100):
            handler.wfile.write(b" ")
            handler.wfile.flush()
            time.sleep(0.05)
    except OSError:
        pass


@pytest.mark.parametrize(
    ("answer", "failure"),
    [
        (lambda h: time.sleep(3), Failure.TIMEOUT),
        (drip, Failure.TIMEOUT),
        (lambda h: send(h, 500, b"{}"), Failure.TOOL_ERROR),
        (lambda h: send(h, 503, b"<html>"), Failure.TOOL_ERROR),
        (lambda h: send(h, 404, b"{}"), Failure.TOOL_ERROR),
        (lambda h: send(h, 401, b"{}"), Failure.DENIED),
        (lambda h: send(h, 200, b"not json"), Failure.TOOL_ERROR),
        (
            lambda h: send(h, 200, json.dumps({"jsonrpc": "2.0", "id": 1, "result": {}}).encode()),
            Failure.TOOL_ERROR,
        ),
    ],
    ids=["silent", "too slow", "500", "503", "404", "401", "not json", "empty result"],
)
def test_a_service_without_a_usable_answer_is_unavailable(
    answer: Callable[[BaseHTTPRequestHandler], None], failure: Failure
) -> None:
    with fake_service(answer) as url:
        tools = CommerceClient(url, SECRET, 0.5).for_organization(NORTHSTAR)
        start = time.monotonic()
        assert tools.order("NS-1001") == Lookup(LookupStatus.UNAVAILABLE, None, failure)
        assert tools.delivery_events("NS-1001").status == LookupStatus.UNAVAILABLE
        assert time.monotonic() - start < 2.5


def test_a_service_that_is_not_running_is_unavailable() -> None:
    url = f"http://127.0.0.1:{free_port()}/mcp"
    tools = CommerceClient(url, SECRET, 1).for_organization(NORTHSTAR)
    assert tools.order("NS-1001") == Lookup(LookupStatus.UNAVAILABLE, None, Failure.UNREACHABLE)
    assert statuses(tools) == {LookupStatus.UNAVAILABLE}


def test_the_token_is_short_and_names_only_the_organization_of_the_session() -> None:
    seen: list[str] = []

    def answer(handler: BaseHTTPRequestHandler) -> None:
        seen.append(handler.headers["Authorization"])
        send(handler, 500, b"{}")

    with fake_service(answer) as url:
        CommerceClient(url, SECRET, 2).for_organization(HARBORLIGHT).order("NS-1001")
    token = seen[0].removeprefix("Bearer ")
    claims = jwt.decode(token, SECRET, algorithms=["HS256"], audience="resolveops-commerce")
    assert claims["org_id"] == HARBORLIGHT and claims["exp"] - claims["iat"] == 60
    assert set(claims) == {"iss", "aud", "scope", "org_id", "iat", "exp"}


def test_plain_http_and_short_secrets_are_refused_by_the_settings() -> None:
    production = {"env": "production", "dev_auth_enabled": False}
    with pytest.raises(ValidationError, match="must use https"):
        settings_for("x", **production)
    settings_for("x", **production, commerce_url="https://commerce.example/mcp")
    with pytest.raises(ValidationError) as refused:
        settings_for("x", commerce_secret=SecretStr("short-secret"))
    assert "short-secret" not in str(refused.value)


# The whole application.


def test_during_an_outage_nothing_is_invented_and_other_pages_work(
    sign_in: SignIn, caplog: pytest.LogCaptureFixture
) -> None:
    agent = sign_in("usr_agent_01")
    case_id = new_case(agent, "NS-1001")
    first = investigate_case(agent, case_id).json()
    assert first["result"] == "eligible"
    state = agent.app.state  # type: ignore[attr-defined]
    working = state.record_tools
    dead = f"http://127.0.0.1:{free_port()}/mcp"
    state.record_tools = CommerceClient(dead, SECRET, 1).for_organization
    caplog.set_level(logging.WARNING)

    refused = agent.post("/api/cases", json={"order_id": "NS-1001", "customer_question": "?"})
    assert (refused.status_code, refused.json()["error"]["code"]) == (503, "records_unavailable")
    run = investigate_case(agent, case_id).json()
    assert (run["result"], run["reason"]) == ("undetermined", "source_unavailable")
    assert (run["outcome"], run["findings"], run["draft_summary"]) == ("abstained", [], None)
    assert {g["kind"] for g in run["gaps"]} == {"source_unavailable"}
    assert agent.get(f"/api/cases/{case_id}/reply-draft").status_code == 503
    assert agent.get("/health/ready").status_code == 200
    assert agent.get(f"/api/cases/{case_id}").status_code == 200

    state.record_tools = working
    again = investigate_case(agent, case_id).json()
    assert (again["result"], again["findings"]) == ("eligible", first["findings"])


def test_a_case_needs_an_order_of_the_same_organization(sign_in: SignIn) -> None:
    for user, foreign in (("usr_agent_01", "HL-2001"), ("usr_hl_agent_01", "NS-1001")):
        client = sign_in(user)
        replies = [
            client.post("/api/cases", json={"order_id": order, "customer_question": "Where?"})
            for order in (foreign, "ZZ-9999")
        ]
        # Another organization's order looks the same as one that does not exist.
        assert {r.status_code for r in replies} == {422}
        [message] = {(r.json()["error"]["code"], r.json()["error"]["message"]) for r in replies}
        assert message == ("order_not_found", "This order does not exist.")


def test_the_api_has_no_way_to_write_records(database: str) -> None:
    lookups = {name for name in vars(CommerceRecords) if not name.startswith("_")}
    assert lookups == {"order", "payment", "delivery_events"}
    with psycopg.connect(app_url(database).replace("+psycopg", ""), autocommit=True) as app:
        assert app.execute("SELECT count(*) FROM company_holidays").fetchone() == (0,)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            app.execute("DELETE FROM company_holidays")
        # The database role of ResolveOps means nothing to the commerce database.
        name = commerce().db.info.dbname
        elsewhere = app_url(name).replace("+psycopg", "")
    with (
        psycopg.connect(elsewhere, autocommit=True) as other,
        pytest.raises(psycopg.errors.InsufficientPrivilege),
    ):
        other.execute("SELECT * FROM orders")

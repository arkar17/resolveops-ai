"""Who may read what, over real HTTP requests."""

import time
from collections.abc import Callable
from typing import Any

import jwt
import psycopg
import pytest
from pydantic import SecretStr, ValidationError
from starlette.testclient import TestClient

from commerce.config import Settings
from commerce.server import create_app
from conftest import SECRET, app_url, call, fill, rpc, token

TOOLS = ("get_order", "get_payment", "get_delivery_events")
HARBORLIGHT = "org_harborlight"


def test_there_are_three_tools_and_none_of_them_takes_an_organization(service: TestClient) -> None:
    tools = rpc(service, token(), "tools/list").json()["result"]["tools"]
    assert {t["name"] for t in tools} == set(TOOLS)
    for tool in tools:
        assert set(tool["inputSchema"]["properties"]) == {"order_id"}
        assert tool["annotations"]["readOnlyHint"] is True


def test_the_records_of_an_order(service: TestClient) -> None:
    order = call(service, "get_order", order_id="NS-1001")["structuredContent"]["order"]
    assert (order["org_id"], order["fulfilment_status"]) == ("org_northstar", "in_transit")
    payment = call(service, "get_payment", order_id="NS-1002")["structuredContent"]["payment"]
    assert payment["status"] == "authorized"
    events = call(service, "get_delivery_events", order_id="NS-1003")["structuredContent"]
    assert [e["event_id"] for e in events["events"]] == [f"dev_1003_{n}" for n in range(1, 6)]
    none = call(service, "get_delivery_events", order_id="NS-1002")["structuredContent"]
    assert none == {"status": "found", "events": []}


@pytest.mark.parametrize("tool", TOOLS)
def test_an_order_of_another_organization_looks_like_a_missing_one(
    service: TestClient, tool: str
) -> None:
    foreign = call(service, tool, token(org_id=HARBORLIGHT), order_id="NS-1001")
    missing = call(service, tool, token(org_id=HARBORLIGHT), order_id="NS-9999")
    assert foreign == missing
    assert foreign["structuredContent"]["status"] == "not_found"


@pytest.mark.parametrize("tool", TOOLS)
def test_an_organization_in_the_arguments_changes_nothing(service: TestClient, tool: str) -> None:
    result = call(
        service, tool, token(org_id=HARBORLIGHT), order_id="NS-1001", org_id="org_northstar"
    )
    assert "NS-1001" not in str(result.get("structuredContent", {}))
    assert result.get("isError") or result["structuredContent"]["status"] == "not_found"


now = int(time.time())
UNSIGNED = jwt.decode(token(), options={"verify_signature": False})
BAD_TOKENS = {
    "none": None,
    "not a token": "abc",
    "another secret": token("another-secret-0123456789-0123456789"),
    "no signature": jwt.encode(
        jwt.decode(token(), options={"verify_signature": False}), None, "none"
    ),
    "another algorithm": token(SECRET * 2, "HS512"),
    "expired": token(iat=now - 200, exp=now - 100),
    "from the future": token(iat=now + 600, exp=now + 660),
    "valid for a day": token(exp=now + 86_400),
    "for another service": token(aud="another-service"),
    "from an unknown client": token(iss="someone"),
    **{f"without {name}": token(**{name: None}) for name in ("exp", "iat", "aud", "iss", "org_id")},
    "empty organization": token(org_id=""),
    "organization as a list": token(org_id=["org_northstar", HARBORLIGHT]),
}


@pytest.mark.parametrize("name", BAD_TOKENS)
def test_a_bad_token_reaches_no_tool(service: TestClient, name: str) -> None:
    for method, params in (
        ("tools/call", {"name": "get_order", "arguments": {"order_id": "NS-1001"}}),
        ("tools/list", {}),
    ):
        response = rpc(service, BAD_TOKENS[name], method, **params)
        assert response.status_code == 401, response.text
        assert "NS-1001" not in response.text


def test_a_token_without_the_scope_is_refused(service: TestClient) -> None:
    arguments = {"order_id": "NS-1001"}
    for scope in ("", "commerce:write"):
        reply = rpc(
            service, token(scope=scope), "tools/call", name="get_order", arguments=arguments
        )
        assert reply.status_code == 403


def test_a_signed_organization_still_needs_a_grant(
    service: TestClient, owner: psycopg.Connection[Any]
) -> None:
    unknown = call(service, "get_order", token(org_id="org_other"), order_id="NS-1001")
    assert unknown["isError"] and "Not allowed" in str(unknown["content"])
    owner.execute("DELETE FROM client_organizations WHERE org_id = %s", [HARBORLIGHT])
    try:
        for tool in TOOLS:
            removed = call(service, tool, token(org_id=HARBORLIGHT), order_id="HL-2001")
            # An error, not "not found": the client must not think that the order is missing.
            assert removed["isError"]
    finally:
        owner.execute(
            "INSERT INTO client_organizations VALUES ('resolveops-api', %s)", [HARBORLIGHT]
        )
    again = call(service, "get_order", token(org_id=HARBORLIGHT), order_id="HL-2001")
    assert again["structuredContent"]["status"] == "found"


def test_the_database_role_can_only_read_what_is_granted(database: str) -> None:
    tables = ("orders", "payments", "delivery_events")
    with psycopg.connect(app_url(database), autocommit=True) as app:

        def visible(client: str, org_id: str) -> list[int]:
            app.execute("SELECT set_config('commerce.client_id', %s, false)", [client])
            app.execute("SELECT set_config('commerce.org_id', %s, false)", [org_id])
            rows = [app.execute(f"SELECT count(*) FROM {t}".encode()).fetchone() for t in tables]
            return [row[0] for row in rows if row]

        assert visible("", "") == [0, 0, 0]
        assert visible("someone", "org_northstar") == [0, 0, 0]
        assert visible("resolveops-api", "org_northstar") == [7, 7, 14]
        assert visible("resolveops-api", HARBORLIGHT) == [1, 1, 1]
        for table in (*tables, "client_organizations"):
            for statement in (
                f"INSERT INTO {table} DEFAULT VALUES",
                f"UPDATE {table} SET org_id = 'x'",
                f"DELETE FROM {table}",
            ):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    app.execute(statement.encode())


def test_a_database_failure_is_an_error_without_details(
    make_database: Callable[[], str], caplog: pytest.LogCaptureFixture
) -> None:
    name = make_database()
    fill(name)
    settings = Settings(
        database_url=SecretStr(app_url(name)),
        client_secret=SecretStr(SECRET),
        allowed_hosts="testserver",
    )
    with TestClient(create_app(settings)) as client:
        assert client.get("/healthz").status_code == 200
        with psycopg.connect(
            f"{app_url(name)}".replace(
                "commerce_app:local-commerce-app", "commerce_owner:local-commerce-owner"
            ),
            autocommit=True,
        ) as owner:
            owner.execute("REVOKE SELECT ON payments, schema_versions FROM commerce_app")
        result = call(client, "get_payment", order_id="NS-1001")
        assert result["isError"] and "could not be read" in str(result["content"])
        assert "permission denied" not in str(result) and "structuredContent" not in result
        assert call(client, "get_order", order_id="NS-1001")["structuredContent"]
        assert client.get("/healthz").status_code == 503


def test_the_health_check_shows_no_records_and_other_paths_do_not_exist(
    service: TestClient,
) -> None:
    assert service.get("/healthz").json() == {"status": "ok"}
    for path in ("/", "/sse", "/.well-known/oauth-protected-resource", "/register"):
        assert service.get(path).status_code == 404


def test_a_foreign_host_header_is_refused(service: TestClient) -> None:
    # A web page cannot reach the tools through a name that points to this computer.
    response = service.post(
        "/mcp", json={}, headers={"Host": "evil.example", "Authorization": f"Bearer {token()}"}
    )
    assert response.status_code in {403, 421}


def test_a_short_secret_is_refused_without_showing_it() -> None:
    with pytest.raises(ValidationError) as refused:
        Settings(database_url=SecretStr("x"), client_secret=SecretStr("short-secret"))
    assert "short-secret" not in str(refused.value)

import logging
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest
from httpx2 import Response

from conftest import SignIn, app_url
from resolveops_api.routes import cases

NEW_CASE = {"order_id": "NS-1001", "customer_question": "  Where is my order?  "}


def test_created_case_can_be_read_and_has_an_audit_event(sign_in: SignIn) -> None:
    client = sign_in("usr_agent_01")
    response = client.post("/api/cases", json=NEW_CASE)
    created = response.json()
    assert created["status"] == "open"
    assert created["customer_question"] == "Where is my order?"
    assert (created["org_id"], created["created_by"]) == ("org_northstar", "usr_agent_01")
    assert (created["assigned_to"], created["assigned_to_name"]) == ("usr_agent_01", "Avery Lin")

    colleague = sign_in("usr_reviewer_01")
    assert colleague.get(f"/api/cases/{created['case_id']}").json() == created

    events = client.get(f"/api/cases/{created['case_id']}/audit-events").json()
    assert events["total"] == 1
    event = events["items"][0]
    assert event["event_type"] == "case.created"
    assert (event["actor_id"], event["actor_role"]) == ("usr_agent_01", "support_agent")
    assert (event["org_id"], event["target_id"]) == ("org_northstar", created["case_id"])
    assert event["request_id"] == response.headers["X-Request-ID"]
    # The customer's words stay in the case and are not copied into the audit trail.
    assert "Where is my order" not in str(event)


def test_a_repeated_request_creates_one_case(sign_in: SignIn) -> None:
    """A browser can send a POST twice if the connection breaks before the response."""
    client = sign_in("usr_agent_01")
    headers = {"Idempotency-Key": "0f8fad5b-d9cb-469f-a165-70867728950e"}

    def create(order_id: str = "NS-1001") -> Response:
        return client.post("/api/cases", json=NEW_CASE | {"order_id": order_id}, headers=headers)

    before = client.get("/api/cases").json()["total"]
    with ThreadPoolExecutor(4) as pool:
        replies = list(pool.map(lambda _: create(), range(4)))
    assert {reply.status_code for reply in replies} == {201}
    [case_id] = {reply.json()["case_id"] for reply in replies}
    assert client.get("/api/cases").json()["total"] == before + 1
    assert client.get(f"/api/cases/{case_id}/audit-events").json()["total"] == 1

    changed = create("NS-1002")
    assert (changed.status_code, changed.json()["error"]["code"]) == (409, "key_reused")
    # The same key from a colleague, and the same case without a key, are new cases.
    colleague = sign_in("usr_reviewer_01").post("/api/cases", json=NEW_CASE, headers=headers)
    again = client.post("/api/cases", json=NEW_CASE)
    ids = [r.json().get("case_id") for r in (colleague, again) if r.status_code == 201]
    assert again.status_code == 201 and case_id not in ids


def test_seeded_case_names_an_assignee_but_no_human_creator(sign_in: SignIn) -> None:
    client = sign_in("usr_agent_01")
    case = client.get("/api/cases/case_0001").json()
    assert (case["created_by"], case["created_by_name"]) == (None, None)
    assert case["assigned_to_name"] == "Avery Lin"
    event = client.get("/api/cases/case_0001/audit-events").json()["items"][0]
    assert (event["event_type"], event["actor_type"]) == ("case.created", "system")


def test_case_is_not_saved_if_its_audit_event_fails(
    sign_in: SignIn, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = sign_in("usr_agent_01")
    before = client.get("/api/cases").json()["total"]

    def fail(*args: object, **kwargs: object) -> None:
        raise RuntimeError("audit unavailable: secret detail")

    monkeypatch.setattr(cases, "record_event", fail)
    response = client.post("/api/cases", json=NEW_CASE)
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert "secret detail" not in response.text
    assert client.get("/api/cases").json()["total"] == before


@pytest.mark.parametrize(
    "change",
    [
        {"order_id": "not an order"},
        {"customer_question": "   "},
        {"customer_question": "x" * 2001},
        {"customer_question": "null\x00byte"},
        {"status": "closed"},
    ],
)
def test_invalid_input_gets_a_consistent_error(sign_in: SignIn, change: dict[str, str]) -> None:
    response = sign_in("usr_agent_01").post("/api/cases", json={**NEW_CASE, **change})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert error["request_id"] == response.headers["X-Request-ID"]
    assert [f["field"] for f in error["fields"]] == list(change)


def test_paging_is_stable_and_bounded(sign_in: SignIn) -> None:
    client = sign_in("usr_hl_agent_01")
    for _ in range(2):
        body = {"order_id": "HL-2001", "customer_question": "Where is it?"}
        assert client.post("/api/cases", json=body).status_code == 201
    everything = client.get("/api/cases").json()
    pages = [client.get(f"/api/cases?limit=1&offset={i}").json() for i in range(3)]
    assert [p["items"][0] for p in pages] == everything["items"][:3]
    assert {p["total"] for p in pages} == {everything["total"]}
    assert client.get("/api/cases?limit=101").status_code == 422


@pytest.mark.parametrize("case_id", ["%00", "case_%00", "CASE_0001", "case_0001'--"])
def test_malformed_case_ids_are_not_found(sign_in: SignIn, case_id: str) -> None:
    assert sign_in("usr_agent_01").get(f"/api/cases/{case_id}").status_code == 404


def test_sign_in_and_denied_access_are_audited(sign_in: SignIn) -> None:
    sign_in("usr_reviewer_01").post("/api/cases", json=NEW_CASE)
    events = sign_in("usr_admin_01").get("/api/audit-events").json()["items"]
    by_reviewer = [e for e in events if e["actor_id"] == "usr_reviewer_01"]
    denied = next(e for e in by_reviewer if e["event_type"] == "access.denied")
    assert denied["target_id"] == "case.create"
    assert any(e["event_type"] == "session.signed_in" for e in by_reviewer)


@pytest.mark.parametrize(
    "statement", ["UPDATE audit_events SET actor_id = 'x'", "DELETE FROM audit_events"]
)
def test_api_role_cannot_change_audit_events(database: str, statement: str) -> None:
    with psycopg.connect(app_url(database).replace("+psycopg", "")) as app:
        app.execute("SELECT set_config('app.org_id', 'org_northstar', true)")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            app.execute(statement)


def test_request_logs_leave_out_content_and_credentials(
    sign_in: SignIn, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = sign_in("usr_agent_01")
    records: list[logging.LogRecord] = []
    handler = logging.Handler()
    handler.emit = records.append  # type: ignore[method-assign]
    logger = logging.getLogger("resolveops")
    monkeypatch.setattr(logger, "handlers", [handler])
    client.post("/api/cases?note=private", json=NEW_CASE)
    logged = str([vars(record) for record in records])
    assert "/api/cases" in logged
    for private in ("Where is my order", "note=private", client.cookies["resolveops_session"]):
        assert private not in logged

"""Proposals, decisions and tickets. The scenarios are in docs/evaluation-plan.md, section 6."""

import itertools
import secrets
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from httpx2 import Response

from commerce_service import commerce
from conftest import SignIn, app_url
from resolveops_api.records import Lookup, LookupStatus, RecordTools
from test_investigations import investigate_case, new_case

AGENT, REVIEWER, ADMIN = "usr_agent_01", "usr_reviewer_01", "usr_admin_01"
numbers = itertools.count(5000)


@pytest.fixture
def order() -> str:
    """A new late order, so that tickets of other tests cannot matter."""
    return add_order()


def add_order() -> str:
    number = next(numbers)
    order_id = f"NS-{number}"
    commerce().db.execute(
        "INSERT INTO orders VALUES ('org_northstar', %s, '2026-02-27', '2026-03-06',"
        " 'in_transit', now())",
        [order_id],
    )
    commerce().db.execute(
        "INSERT INTO payments VALUES ('org_northstar', %s, %s, 'captured', NULL, now())",
        [f"pay_{number}", order_id],
    )
    add_event(order_id, "pickup_confirmed", "2026-03-02")
    return order_id


def add_event(order_id: str, kind: str, day: str) -> None:
    commerce().db.execute(
        "INSERT INTO delivery_events VALUES ('org_northstar', %s, %s, %s, %s, %s)",
        [f"dev_{secrets.token_hex(6)}", order_id, kind, day, day],
    )


def submit(client: TestClient, case_id: str, run_id: str, **changes: Any) -> Response:
    key = changes.pop("key", None) or secrets.token_hex(16)
    body = {"run_id": run_id, "summary": "No movement since 2 March."} | changes
    return client.post(
        f"/api/cases/{case_id}/proposals", json=body, headers={"Idempotency-Key": key}
    )


def proposed(client: TestClient, order_id: str) -> dict[str, Any]:
    case_id = new_case(client, order_id)
    run = investigate_case(client, case_id).json()
    assert run["result"] == "eligible", run
    response = submit(client, case_id, run["run_id"])
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def decide(client: TestClient, proposal: dict[str, Any], action: str, **body: Any) -> Response:
    values = {"payload_hash": proposal["payload_hash"]} | body
    return client.post(f"/api/proposals/{proposal['proposal_id']}/{action}", json=values)


def code(response: Response) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


def tickets(owner: psycopg.Connection, order_id: str) -> int:
    row = owner.execute("SELECT count(*) FROM tickets WHERE order_id = %s", [order_id]).fetchone()
    assert row
    count: int = row[0]
    return count


@contextmanager
def role(owner: psycopg.Connection, user_id: str, new: str) -> Iterator[None]:
    [(old,)] = owner.execute(
        "SELECT role FROM memberships WHERE user_id = %s", [user_id]
    ).fetchall()
    change = "UPDATE memberships SET role = %s WHERE user_id = %s"
    owner.execute(change, [new, user_id])
    try:
        yield
    finally:
        owner.execute(change, [old, user_id])


def test_a_different_reviewer_approves_and_one_ticket_exists(
    sign_in: SignIn, owner: psycopg.Connection, order: str
) -> None:
    agent, reviewer = sign_in(AGENT), sign_in(REVIEWER)
    proposal = proposed(agent, order)
    case = f"/api/cases/{proposal['case_id']}"
    assert (proposal["status"], proposal["ticket_id"]) == ("pending", None)
    assert agent.get(case).json()["status"] == "awaiting_approval"
    waiting = reviewer.get("/api/proposals?status=pending&limit=100").json()["items"]
    assert proposal["proposal_id"] in {p["proposal_id"] for p in waiting}
    # The reviewer sees the evidence and the gaps, not only the summary.
    seen = reviewer.get(f"/api/proposals/{proposal['proposal_id']}").json()
    assert seen["investigation"]["evidence"] and seen["investigation"]["gaps"]

    approved = decide(reviewer, proposal, "approve").json()
    assert (approved["status"], approved["decided_by"]) == ("approved", REVIEWER)
    assert approved["ticket_id"].startswith("tkt_")
    assert agent.get(case).json()["status"] == "action_completed"
    # The same decision again, for example after a lost response.
    assert decide(reviewer, proposal, "approve").json() == approved
    assert code(decide(reviewer, proposal, "reject", reason="No")) == (409, "already_decided")
    assert tickets(owner, order) == 1

    events = agent.get(f"{case}/audit-events").json()["items"]
    assert [e["event_type"] for e in reversed(events)] == [
        "case.created",
        "investigation.completed",
        "approval.requested",
        "approval.approved",
        "ticket.created",
    ]
    assert events[0]["actor_id"] == REVIEWER
    assert "No movement" not in str(events)
    assert code(investigate_case(agent, proposal["case_id"])) == (409, "case_not_ready")


def test_admins_agents_and_other_organizations_cannot_decide(
    sign_in: SignIn, owner: psycopg.Connection, order: str
) -> None:
    proposal = proposed(sign_in(AGENT), order)
    path = f"/api/proposals/{proposal['proposal_id']}"
    for user in (AGENT, ADMIN):
        client = sign_in(user)
        assert client.get(path).status_code == 200
        assert code(decide(client, proposal, "approve")) == (403, "permission_denied")
        assert code(decide(client, proposal, "reject", reason="No")) == (403, "permission_denied")
    for user in (REVIEWER, ADMIN):
        client = sign_in(user)
        run_id = proposal["run_id"]
        assert submit(client, proposal["case_id"], run_id).status_code == 403
        assert client.post(f"{path}/withdraw").status_code == 403
    with role(owner, "usr_hl_admin_01", "reviewer"):
        foreign = sign_in("usr_hl_admin_01")
        assert foreign.get(path).status_code == 404
        assert foreign.get("/api/proposals").json() == {"items": [], "total": 0}
        assert code(decide(foreign, proposal, "approve")) == (404, "not_found")
        assert foreign.get(f"/api/cases/{proposal['case_id']}/proposals").status_code == 404
    foreign = sign_in("usr_hl_agent_01")
    assert submit(foreign, proposal["case_id"], proposal["run_id"]).status_code == 404
    assert tickets(owner, order) == 0


def test_a_proposer_who_becomes_a_reviewer_still_cannot_approve(
    sign_in: SignIn, owner: psycopg.Connection, order: str
) -> None:
    agent = sign_in(AGENT)
    proposal = proposed(agent, order)
    with role(owner, AGENT, "reviewer"):
        for action, extra in (("approve", {}), ("reject", {"reason": "No"})):
            assert code(decide(agent, proposal, action, **extra)) == (403, "own_proposal")
    audit = sign_in(ADMIN).get("/api/audit-events").json()["items"]
    denied = next(e for e in audit if e["target_id"] == proposal["proposal_id"])
    assert (denied["event_type"], denied["details"]) == ("access.denied", {"code": "own_proposal"})
    # The database refuses it too, whatever the code does.
    with pytest.raises(psycopg.errors.CheckViolation):
        owner.execute(
            "UPDATE ticket_proposals SET status = 'approved', decided_by = proposed_by"
            " WHERE proposal_id = %s",
            [proposal["proposal_id"]],
        )
    with role(owner, REVIEWER, "support_agent"):
        assert decide(sign_in(REVIEWER), proposal, "approve").status_code == 403
    assert tickets(owner, order) == 0


CHANGES = {
    "payment": "UPDATE payments SET status = 'failed' WHERE order_id = %s",
    "status": "UPDATE orders SET fulfilment_status = 'cancelled' WHERE order_id = %s",
    "date": "UPDATE orders SET promised_delivery_date = '2026-03-05' WHERE order_id = %s",
    # A harmless scan is also a change: the reviewer judged other facts (APR-9).
    "event": "INSERT INTO delivery_events SELECT org_id, 'dev_new_' || order_id, order_id,"
    " 'arrived_at_facility', now(), now() FROM orders WHERE order_id = %s",
}


@pytest.mark.parametrize("change", CHANGES)
def test_changed_facts_invalidate_the_proposal(
    sign_in: SignIn, owner: psycopg.Connection, order: str, change: str
) -> None:
    agent, reviewer = sign_in(AGENT), sign_in(REVIEWER)
    proposal = proposed(agent, order)
    commerce().db.execute(CHANGES[change], [order])
    assert code(decide(reviewer, proposal, "approve")) == (409, "facts_changed")
    after = agent.get(f"/api/proposals/{proposal['proposal_id']}").json()
    assert (after["status"], after["decided_by"]) == ("invalidated", None)
    assert code(decide(reviewer, proposal, "approve")) == (409, "already_decided")
    assert agent.get(f"/api/cases/{proposal['case_id']}").json()["status"] == "investigated"
    # The old investigation cannot be proposed again.
    again = submit(agent, proposal["case_id"], proposal["run_id"])
    assert code(again) == (409, "investigation_outdated")
    assert tickets(owner, order) == 0


def test_facts_that_change_before_the_proposal_are_noticed(
    sign_in: SignIn, owner: psycopg.Connection, order: str
) -> None:
    agent = sign_in(AGENT)
    case_id = new_case(agent, order)
    run_id = investigate_case(agent, case_id).json()["run_id"]
    add_event(order, "arrived_at_facility", "2026-03-04")
    assert code(submit(agent, case_id, run_id)) == (409, "facts_changed")
    newer = investigate_case(agent, case_id).json()["run_id"]
    assert code(submit(agent, case_id, run_id)) == (409, "investigation_outdated")
    assert submit(agent, case_id, newer).status_code == 201


def test_an_expired_proposal_creates_nothing(
    sign_in: SignIn, owner: psycopg.Connection, order: str
) -> None:
    agent, reviewer = sign_in(AGENT), sign_in(REVIEWER)
    proposal = proposed(agent, order)
    hours = owner.execute(
        "SELECT extract(epoch FROM expires_at - proposed_at) / 3600 FROM ticket_proposals"
        " WHERE proposal_id = %s",
        [proposal["proposal_id"]],
    ).fetchone()
    assert hours and hours[0] == 24
    owner.execute(
        "UPDATE ticket_proposals SET expires_at = now() WHERE proposal_id = %s",
        [proposal["proposal_id"]],
    )
    assert code(decide(reviewer, proposal, "approve")) == (409, "proposal_expired")
    case = agent.get(f"/api/cases/{proposal['case_id']}").json()
    assert case["status"] == "investigated"
    after = agent.get(f"/api/proposals/{proposal['proposal_id']}").json()
    assert (after["status"], after["decided_by"]) == ("expired", None)
    assert code(decide(reviewer, proposal, "approve")) == (409, "proposal_expired")
    events = agent.get(f"/api/cases/{proposal['case_id']}/audit-events").json()["items"]
    expired = [e for e in events if e["event_type"] == "approval.expired"]
    assert [e["actor_type"] for e in expired] == ["system"]
    again = submit(agent, proposal["case_id"], proposal["run_id"])
    assert code(again) == (409, "investigation_outdated")
    assert tickets(owner, order) == 0


def test_an_expiry_is_noticed_without_a_decision(
    sign_in: SignIn, owner: psycopg.Connection, order: str
) -> None:
    agent = sign_in(AGENT)
    proposal = proposed(agent, order)
    owner.execute(
        "UPDATE ticket_proposals SET expires_at = now() WHERE proposal_id = %s",
        [proposal["proposal_id"]],
    )
    listed = agent.get("/api/cases?limit=100").json()["items"]
    assert {c["case_id"]: c["status"] for c in listed}[proposal["case_id"]] == "investigated"


def test_two_reviewers_and_repeated_clicks_give_one_ticket(
    sign_in: SignIn, owner: psycopg.Connection, order: str
) -> None:
    proposal = proposed(sign_in(AGENT), order)
    with role(owner, ADMIN, "reviewer"):
        clients = [sign_in(REVIEWER), sign_in(ADMIN)] * 3
        with ThreadPoolExecutor(6) as pool:
            replies = list(pool.map(lambda c: decide(c, proposal, "approve"), clients))
    winners = {r.json()["decided_by"] for r in replies if r.status_code == 200}
    assert len(winners) == 1 and sum(r.status_code == 200 for r in replies) == 3
    assert {code(r) for r in replies if r.status_code != 200} == {(409, "already_decided")}
    assert tickets(owner, order) == 1


def test_one_open_ticket_for_each_order_and_type(
    sign_in: SignIn, owner: psycopg.Connection, order: str
) -> None:
    """Two cases for the same order, approved at the same moment."""
    agent, reviewer = sign_in(AGENT), sign_in(REVIEWER)
    proposals = [proposed(agent, order) for _ in range(2)]
    with ThreadPoolExecutor(2) as pool:
        replies = list(pool.map(lambda p: decide(reviewer, p, "approve"), proposals))
    assert sorted(r.status_code for r in replies) == [200, 409]
    refused = next(r for r in replies if r.status_code == 409)
    ticket = next(r for r in replies if r.status_code == 200).json()["ticket_id"]
    assert code(refused) == (409, "open_ticket_exists")
    assert ticket in refused.json()["error"]["message"]
    assert tickets(owner, order) == 1
    # A new investigation says so, and does not permit another ticket.
    later = investigate_case(agent, new_case(agent, order)).json()
    assert (later["result"], later["reason"]) == ("not_eligible", "open_ticket_exists")

    # Another type for the same order is separate work.
    add_event(order, "delivered", "2026-03-10")
    other = proposed(agent, order)
    assert other["investigation_type"] == "record_conflict"
    assert decide(reviewer, other, "approve").status_code == 200
    # The database refuses a second open ticket of a type by itself.
    with pytest.raises(psycopg.errors.UniqueViolation, match="uq_tickets_one_open"):
        owner.execute(
            "INSERT INTO ticket_proposals SELECT org_id, 'prop_copy', case_id, run_id, order_id,"
            " investigation_type, summary, payload_hash, facts_hash, status, proposed_by,"
            " proposed_at, expires_at, decided_by, decided_at, decision_reason"
            " FROM ticket_proposals WHERE proposal_id = %s",
            [other["proposal_id"]],
        )
        owner.execute(
            "INSERT INTO tickets SELECT org_id, 'tkt_copy', 'prop_copy', proposal_status, case_id,"
            " order_id, investigation_type, summary, status, created_at FROM tickets"
            " WHERE proposal_id = %s",
            [other["proposal_id"]],
        )


def test_a_repeated_proposal_is_the_same_proposal(sign_in: SignIn, order: str) -> None:
    agent = sign_in(AGENT)
    case_id = new_case(agent, order)
    run_id = investigate_case(agent, case_id).json()["run_id"]
    key = secrets.token_hex(16)
    with ThreadPoolExecutor(3) as pool:
        replies = list(pool.map(lambda _: submit(agent, case_id, run_id, key=key), range(3)))
    assert {r.status_code for r in replies} == {201}
    assert len({r.json()["proposal_id"] for r in replies}) == 1
    changed = submit(agent, case_id, run_id, key=key, summary="Other")
    assert code(changed) == (409, "key_reused")
    assert code(submit(agent, case_id, run_id)) == (409, "case_not_ready")
    assert code(investigate_case(agent, case_id)) == (409, "case_not_ready")


def test_only_an_eligible_investigation_can_be_proposed(sign_in: SignIn) -> None:
    agent = sign_in(AGENT)
    for order_id in ("NS-1002", "NS-1004", "NS-1005", "NS-1006"):
        case_id = new_case(agent, order_id)
        assert code(submit(agent, case_id, "run_none")) == (409, "case_not_ready")
        run_id = investigate_case(agent, case_id).json()["run_id"]
        assert code(submit(agent, case_id, run_id)) == (409, "not_eligible")
        assert submit(agent, case_id, run_id, summary="  ").status_code == 422
        assert submit(agent, case_id, run_id, investigation_type="x").status_code == 422


def test_reject_needs_a_reason_and_withdraw_needs_the_proposer(
    sign_in: SignIn, owner: psycopg.Connection, order: str
) -> None:
    agent, reviewer = sign_in(AGENT), sign_in(REVIEWER)
    proposal = proposed(agent, order)
    assert decide(reviewer, proposal, "reject").status_code == 422
    assert decide(reviewer, proposal, "reject", reason=" ").status_code == 422
    rejected = decide(reviewer, proposal, "reject", reason="The summary is too short.").json()
    assert (rejected["status"], rejected["decision_reason"]) == (
        "rejected",
        "The summary is too short.",
    )
    # The facts did not change, so a corrected proposal is allowed.
    better = submit(agent, proposal["case_id"], proposal["run_id"], summary="Better.").json()
    assert better["proposal_id"] != proposal["proposal_id"]
    path = f"/api/proposals/{better['proposal_id']}/withdraw"
    with role(owner, REVIEWER, "support_agent"):
        assert code(sign_in(REVIEWER).post(path)) == (403, "not_your_proposal")
    assert agent.post(path).json()["status"] == "cancelled"
    assert agent.post(path).json()["status"] == "cancelled"
    assert code(decide(reviewer, better, "approve")) == (409, "already_decided")
    assert tickets(owner, order) == 0


def test_the_reviewer_approves_exactly_what_was_shown(
    sign_in: SignIn, owner: psycopg.Connection, order: str
) -> None:
    proposal = proposed(sign_in(AGENT), order)
    reviewer = sign_in(REVIEWER)
    other = decide(reviewer, proposal, "approve", payload_hash="sha256:other")
    assert code(other) == (409, "content_changed")
    # Someone with direct access changed the stored text.
    owner.execute(
        "UPDATE ticket_proposals SET summary = 'Refund it' WHERE proposal_id = %s",
        [proposal["proposal_id"]],
    )
    assert code(decide(reviewer, proposal, "approve")) == (409, "content_changed")
    assert tickets(owner, order) == 0


def test_a_silent_system_delays_the_decision_and_does_not_end_it(
    sign_in: SignIn, order: str
) -> None:
    reviewer = sign_in(REVIEWER)
    proposal = proposed(sign_in(AGENT), order)
    state = reviewer.app.state  # type: ignore[attr-defined]
    working = state.record_tools

    def silent(org_id: str) -> RecordTools:
        tools: RecordTools = working(org_id)
        tools.payment = lambda _: Lookup(LookupStatus.UNAVAILABLE)  # type: ignore[method-assign]
        return tools

    state.record_tools = silent
    assert code(decide(reviewer, proposal, "approve")) == (503, "records_unavailable")
    state.record_tools = working
    assert decide(reviewer, proposal, "approve").json()["status"] == "approved"


def test_nothing_is_saved_if_the_audit_event_fails(
    sign_in: SignIn, owner: psycopg.Connection, order: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    proposal = proposed(sign_in(AGENT), order)
    reviewer = sign_in(REVIEWER)

    def fail(*args: object, **kwargs: object) -> None:
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr("resolveops_api.tickets.record_event", fail)
    assert decide(reviewer, proposal, "approve").status_code == 500
    monkeypatch.undo()
    assert tickets(owner, order) == 0
    assert reviewer.get(f"/api/proposals/{proposal['proposal_id']}").json()["status"] == "pending"
    assert decide(reviewer, proposal, "approve").json()["ticket_id"]


def test_the_database_protects_decisions_and_tickets(
    sign_in: SignIn, database: str, owner: psycopg.Connection, order: str
) -> None:
    proposal = proposed(sign_in(AGENT), order)
    copy_to_ticket = (
        "INSERT INTO tickets SELECT org_id, 'tkt_x', proposal_id, '{}', case_id, order_id,"
        " investigation_type, summary, 'open', now() FROM ticket_proposals WHERE proposal_id = %s"
    )
    # No ticket without an approved proposal, not even for the schema owner.
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        owner.execute(copy_to_ticket.format("approved"), [proposal["proposal_id"]])
    with pytest.raises(psycopg.errors.CheckViolation):
        owner.execute(copy_to_ticket.format("pending"), [proposal["proposal_id"]])
    with psycopg.connect(app_url(database).replace("+psycopg", ""), autocommit=True) as app:
        assert app.execute("SELECT count(*) FROM ticket_proposals").fetchone() == (0,)
        app.execute("SELECT set_config('app.org_id', 'org_northstar', false)")
        app.execute("SELECT set_config('app.user_id', 'usr_admin_01', false)")
        app.execute("SELECT set_config('app.role', 'admin', false)")
        for statement in (
            "UPDATE ticket_proposals SET summary = 'x'",
            "DELETE FROM ticket_proposals",
            "UPDATE tickets SET summary = 'x'",
            "DELETE FROM tickets",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                app.execute(statement)
        # An admin's session cannot record a decision.
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level security"):
            app.execute(
                "UPDATE ticket_proposals SET status = 'approved', decided_by = 'usr_admin_01'"
                " WHERE proposal_id = %s",
                [proposal["proposal_id"]],
            )
    decide(sign_in(REVIEWER), proposal, "reject", reason="No")
    with pytest.raises(psycopg.errors.RaiseException, match="cannot change"):
        owner.execute(
            "UPDATE ticket_proposals SET status = 'pending', decided_by = NULL"
            " WHERE proposal_id = %s",
            [proposal["proposal_id"]],
        )

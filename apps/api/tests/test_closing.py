"""Closing tickets and cases: who may, what stays, and what two people can do at once."""

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from httpx2 import Response

from conftest import SignIn, app_url, owner_url
from test_investigations import investigate_case, new_case
from test_proposals import (
    ADMIN,
    AGENT,
    REVIEWER,
    add_event,
    add_order,
    code,
    decide,
    order,
    proposed,
    role,
    submit,
    tickets,
)

__all__ = ["order"]  # A fixture.
FOREIGN_AGENT = "usr_hl_agent_01"


def close_ticket(client: TestClient, ticket_id: str, **changes: Any) -> Response:
    body = {"outcome": "resolved", "reason": "The carrier found the parcel."} | changes
    return client.post(f"/api/tickets/{ticket_id}/close", json=body)


def close_case(
    client: TestClient, case_id: str, reason: str = "The customer agreed.", key: str = ""
) -> Response:
    headers = {"Idempotency-Key": key} if key else {}
    return client.post(f"/api/cases/{case_id}/close", json={"reason": reason}, headers=headers)


def with_ticket(agent: TestClient, reviewer: TestClient, order_id: str) -> dict[str, Any]:
    response = decide(reviewer, proposed(agent, order_id), "approve")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def events(client: TestClient, case_id: str) -> list[str]:
    items = client.get(f"/api/cases/{case_id}/audit-events?limit=100").json()["items"]
    return [e["event_type"] for e in reversed(items)]


def test_a_ticket_and_then_its_case_close_and_everything_stays(sign_in: SignIn, order: str) -> None:
    agent, reviewer = sign_in(AGENT), sign_in(REVIEWER)
    approved = with_ticket(agent, reviewer, order)
    case_id, ticket_id = approved["case_id"], approved["ticket_id"]
    refused = close_case(agent, case_id)
    assert code(refused) == (409, "ticket_open")
    assert ticket_id in refused.json()["error"]["message"]

    closed = close_ticket(agent, ticket_id, reason="  Found.  ").json()
    assert (closed["status"], closed["close_outcome"], closed["close_reason"]) == (
        "closed",
        "resolved",
        "Found.",
    )
    assert (closed["closed_by"], closed["closed_by_name"]) == (AGENT, "Avery Lin")
    case = close_case(agent, case_id).json()
    assert (case["status"], case["closed_by_name"]) == ("closed", "Avery Lin")
    assert case["close_reason"] == "The customer agreed."

    # The approval, the ticket and the investigation can still be read.
    kept = agent.get(f"/api/proposals/{approved['proposal_id']}").json()
    assert kept == approved
    listed = agent.get(f"/api/cases/{case_id}/tickets").json()
    assert listed == {"items": [closed], "total": 1}
    assert reviewer.get(f"/api/tickets/{ticket_id}").json() == closed
    assert events(agent, case_id) == [
        "case.created",
        "investigation.completed",
        "approval.requested",
        "approval.approved",
        "ticket.created",
        "ticket.closed",
        "case.closed",
    ]
    last = agent.get(f"/api/cases/{case_id}/audit-events").json()["items"][:2]
    assert last[0]["details"] == {"previous_status": "action_completed"}
    assert last[1]["details"] == {"outcome": "resolved", "investigation_type": "carrier_delay"}
    assert {e["actor_id"] for e in last} == {AGENT}

    # Nothing more can happen in a closed case.
    assert code(investigate_case(agent, case_id)) == (409, "case_closed")
    assert submit(agent, case_id, approved["run_id"]).status_code == 409
    assert code(agent.get(f"/api/cases/{case_id}/reply-draft")) == (409, "case_closed")


def test_only_agents_of_the_same_organization_can_close(
    sign_in: SignIn, owner: psycopg.Connection, order: str
) -> None:
    agent = sign_in(AGENT)
    ticket = with_ticket(agent, sign_in(REVIEWER), order)
    other_case = new_case(agent, order)
    for user, status in ((REVIEWER, 403), (ADMIN, 403), (FOREIGN_AGENT, 404)):
        client = sign_in(user)
        assert close_ticket(client, ticket["ticket_id"]).status_code == status
        assert close_case(client, other_case).status_code == status
    foreign = sign_in(FOREIGN_AGENT)
    assert foreign.get(f"/api/tickets/{ticket['ticket_id']}").status_code == 404
    assert foreign.get(f"/api/cases/{ticket['case_id']}/tickets").status_code == 404
    missing = close_ticket(foreign, "tkt_does_not_exist").json()["error"]
    hidden = close_ticket(foreign, ticket["ticket_id"]).json()["error"]
    assert (missing["code"], missing["message"]) == (hidden["code"], hidden["message"])
    assert agent.get(f"/api/tickets/{ticket['ticket_id']}").json()["status"] == "open"
    denied = sign_in(ADMIN).get("/api/audit-events?limit=100").json()["items"]
    assert {REVIEWER, ADMIN} <= {
        e["actor_id"] for e in denied if e["event_type"] == "access.denied"
    }
    # Another agent of the organization may close it, not only the one who proposed it.
    with role(owner, ADMIN, "support_agent"):
        assert close_ticket(sign_in(ADMIN), ticket["ticket_id"]).json()["closed_by"] == ADMIN


@pytest.mark.parametrize(
    "body",
    [
        {"outcome": "resolved"},
        {"outcome": "resolved", "reason": "   "},
        {"outcome": "resolved", "reason": "x" * 501},
        {"outcome": "lost", "reason": "x"},
        {"reason": "x"},
        {"outcome": "resolved", "reason": "x", "closed_by": "usr_admin_01"},
    ],
)
def test_closing_needs_a_known_outcome_and_a_reason(sign_in: SignIn, body: dict[str, str]) -> None:
    agent = sign_in(AGENT)
    assert agent.post("/api/tickets/tkt_x/close", json=body).status_code == 422
    if "outcome" in body and body["outcome"] == "resolved":
        case_body = {k: v for k, v in body.items() if k != "outcome"}
        if case_body != {"reason": "x"}:
            assert agent.post("/api/cases/case_0001/close", json=case_body).status_code == 422


@pytest.mark.parametrize("outcome", ["resolved", "duplicate", "no_action_required"])
def test_a_repeated_closure_changes_nothing(sign_in: SignIn, order: str, outcome: str) -> None:
    agent = sign_in(AGENT)
    ticket = with_ticket(agent, sign_in(REVIEWER), order)
    ticket_id, case_id = ticket["ticket_id"], ticket["case_id"]
    with ThreadPoolExecutor(6) as pool:
        replies = list(
            pool.map(lambda _: close_ticket(agent, ticket_id, outcome=outcome), range(6))
        )
    assert {r.status_code for r in replies} == {200}
    assert len({r.text for r in replies}) == 1
    other = "duplicate" if outcome == "resolved" else "resolved"
    for change in ({"outcome": other}, {"reason": "Another reason"}):
        again = close_ticket(agent, ticket_id, **({"outcome": outcome} | change))
        assert code(again) == (409, "already_closed")

    with ThreadPoolExecutor(6) as pool:
        replies = list(pool.map(lambda _: close_case(agent, case_id), range(6)))
    assert {r.status_code for r in replies} == {200}
    assert len({r.text for r in replies}) == 1
    assert code(close_case(agent, case_id, "Another reason")) == (409, "already_closed")
    history = events(agent, case_id)
    assert (history.count("ticket.closed"), history.count("case.closed")) == (1, 1)


def test_two_different_closures_at_once_give_one_result(sign_in: SignIn, order: str) -> None:
    agent = sign_in(AGENT)
    ticket_id = with_ticket(agent, sign_in(REVIEWER), order)["ticket_id"]
    with ThreadPoolExecutor(2) as pool:
        replies = list(
            pool.map(lambda o: close_ticket(agent, ticket_id, outcome=o), ["resolved", "duplicate"])
        )
    assert sorted(r.status_code for r in replies) == [200, 409]
    winner = next(r for r in replies if r.status_code == 200).json()
    assert agent.get(f"/api/tickets/{ticket_id}").json() == winner


def test_a_case_without_a_ticket_can_close_and_one_with_a_proposal_cannot(
    sign_in: SignIn, order: str
) -> None:
    agent = sign_in(AGENT)
    assert close_case(agent, new_case(agent, order)).json()["status"] == "closed"
    investigated = new_case(agent, order)
    investigate_case(agent, investigated)
    assert close_case(agent, investigated).status_code == 200
    # A ticket of another case for the same order does not hold this case open.
    proposal = proposed(agent, order)
    assert code(close_case(agent, proposal["case_id"])) == (409, "proposal_waiting")
    agent.post(f"/api/proposals/{proposal['proposal_id']}/withdraw")
    assert close_case(agent, proposal["case_id"]).status_code == 200


def test_a_new_ticket_after_a_closed_one_needs_the_whole_path_again(
    sign_in: SignIn, owner: psycopg.Connection, order: str
) -> None:
    agent, reviewer = sign_in(AGENT), sign_in(REVIEWER)
    first = with_ticket(agent, reviewer, order)
    case_id = first["case_id"]
    assert code(investigate_case(agent, case_id)) == (409, "case_not_ready")
    close_ticket(agent, first["ticket_id"])
    # The old investigation and approval cannot be used again.
    assert code(submit(agent, case_id, first["run_id"])) == (409, "case_not_ready")
    assert decide(reviewer, first, "approve").json()["ticket_id"] == first["ticket_id"]
    assert tickets(owner, order) == 1

    run = investigate_case(agent, case_id).json()
    assert run["result"] == "eligible"
    assert "An earlier carrier delay ticket for this order was closed" in str(run["findings"])
    assert f"ticket:{first['ticket_id']}" in {e["source_id"] for e in run["evidence"]}
    second = decide(reviewer, submit(agent, case_id, run["run_id"]).json(), "approve").json()
    assert second["ticket_id"] != first["ticket_id"]
    listed = agent.get(f"/api/cases/{case_id}/tickets").json()["items"]
    assert [t["status"] for t in listed] == ["open", "closed"]
    assert code(close_case(agent, case_id)) == (409, "ticket_open")


def test_a_proposal_from_before_a_finished_ticket_is_not_used(
    sign_in: SignIn, owner: psycopg.Connection, order: str
) -> None:
    """Two cases for one order. The first ticket is created and closed while the second waits."""
    agent, reviewer = sign_in(AGENT), sign_in(REVIEWER)
    waiting = proposed(agent, order)
    done = with_ticket(agent, reviewer, order)
    close_ticket(agent, done["ticket_id"])
    assert code(decide(reviewer, waiting, "approve")) == (409, "facts_changed")
    assert tickets(owner, order) == 1
    run = investigate_case(agent, waiting["case_id"]).json()
    again = submit(agent, waiting["case_id"], run["run_id"]).json()
    assert decide(reviewer, again, "approve").status_code == 200
    # A closed ticket of another type is separate work.
    add_event(order, "delivered", "2026-03-10")
    conflict = with_ticket(agent, reviewer, order)
    assert conflict["investigation_type"] == "record_conflict"


def test_closing_and_approving_at_once_never_breaks_the_rules(
    sign_in: SignIn, owner: psycopg.Connection
) -> None:
    agent, reviewer = sign_in(AGENT), sign_in(REVIEWER)
    for _ in range(6):
        race(agent, reviewer, owner)


def race(agent: TestClient, reviewer: TestClient, owner: psycopg.Connection) -> None:
    order_id = add_order()
    waiting = proposed(agent, order_id)
    done = with_ticket(agent, reviewer, order_id)
    start = threading.Barrier(4)

    def at_once(action: Callable[[], Response]) -> int:
        start.wait()
        return action().status_code

    with ThreadPoolExecutor(4) as pool:
        ticket, approval, *cases = pool.map(
            at_once,
            [
                lambda: close_ticket(agent, done["ticket_id"]),
                lambda: decide(reviewer, waiting, "approve"),
                lambda: close_case(agent, done["case_id"]),
                lambda: close_case(agent, waiting["case_id"]),
            ],
        )
    # Either the first ticket was still open, or its end was a new fact.
    assert (ticket, approval) == (200, 409)
    assert set(cases) <= {200, 409}
    assert tickets(owner, order_id) == 1
    broken = owner.execute(
        "SELECT count(*) FROM cases c JOIN tickets t USING (org_id, case_id)"
        " WHERE c.status = 'closed' AND t.status = 'open'"
    ).fetchone()
    assert broken == (0,)


def test_approving_and_closing_the_same_case_at_once(
    sign_in: SignIn, owner: psycopg.Connection
) -> None:
    agent, reviewer = sign_in(AGENT), sign_in(REVIEWER)
    for _ in range(4):
        proposal = proposed(agent, add_order())
        with ThreadPoolExecutor(2) as pool:
            approval = pool.submit(decide, reviewer, proposal, "approve")
            closing = pool.submit(close_case, agent, proposal["case_id"])
        assert approval.result().status_code == 200
        assert code(closing.result())[1] in {"ticket_open", "proposal_waiting"}


def test_the_database_repeats_the_lifecycle_rules(
    sign_in: SignIn, database: str, owner: psycopg.Connection, order: str
) -> None:
    agent = sign_in(AGENT)
    ticket = with_ticket(agent, sign_in(REVIEWER), order)
    key = [ticket["ticket_id"]]
    details = "closed_by = 'usr_agent_01', closed_at = now(), close_reason = 'x'"
    close_it = f"UPDATE cases SET status = 'closed', {details} WHERE case_id = %s"
    # Not even the schema owner.
    with pytest.raises(psycopg.errors.RaiseException, match="open ticket"):
        owner.execute(close_it, [ticket["case_id"]])
    with pytest.raises(psycopg.errors.CheckViolation, match="ck_tickets_closed"):
        owner.execute("UPDATE tickets SET status = 'closed' WHERE ticket_id = %s", key)
    with psycopg.connect(app_url(database).replace("+psycopg", ""), autocommit=True) as app:
        app.execute("SELECT set_config('app.org_id', 'org_northstar', false)")
        close = f"UPDATE tickets SET status = 'closed', close_outcome = 'resolved', {details}"
        for user, user_role in ((AGENT, "reviewer"), (AGENT, "admin"), (ADMIN, "support_agent")):
            app.execute("SELECT set_config('app.user_id', %s, false)", [user])
            app.execute("SELECT set_config('app.role', %s, false)", [user_role])
            for statement, values in (
                (f"{close} WHERE ticket_id = %s", key),
                (close_it, ["case_0002"]),
            ):
                with pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level"):
                    app.execute(statement, values)
        for statement in ("UPDATE tickets SET summary = 'x'", "DELETE FROM tickets"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                app.execute(statement)
        app.execute("SELECT set_config('app.org_id', 'org_harborlight', false)")
        assert app.execute(f"{close} WHERE ticket_id = %s", key).rowcount == 0

    close_ticket(agent, ticket["ticket_id"])
    with pytest.raises(psycopg.errors.RaiseException, match="closed ticket cannot change"):
        owner.execute("UPDATE tickets SET close_reason = 'y' WHERE ticket_id = %s", key)
    close_case(agent, ticket["case_id"])
    with pytest.raises(psycopg.errors.RaiseException, match="closed case cannot change"):
        owner.execute("UPDATE cases SET status = 'open' WHERE case_id = %s", [ticket["case_id"]])


def test_the_database_orders_a_new_ticket_and_a_closing_case(
    sign_in: SignIn, database: str, owner: psycopg.Connection, order: str
) -> None:
    """Two writers that skip the locks of the application. The second one waits and is refused."""
    proposal = proposed(sign_in(AGENT), order)
    case_id = proposal["case_id"]
    owner.execute(
        "UPDATE ticket_proposals SET status = 'approved', decided_by = 'usr_reviewer_01',"
        " decided_at = now() WHERE proposal_id = %s",
        [proposal["proposal_id"]],
    )
    add = (
        "INSERT INTO tickets (org_id, ticket_id, proposal_id, proposal_status, case_id, order_id,"
        " investigation_type, summary, status, created_at)"
        " SELECT org_id, 'tkt_race', proposal_id, status, case_id, order_id, investigation_type,"
        " summary, 'open', now() FROM ticket_proposals WHERE proposal_id = %s"
    )
    close = (
        "UPDATE cases SET status = 'closed', closed_by = 'usr_agent_01', closed_at = now(),"
        " close_reason = 'x' WHERE case_id = %s"
    )
    dsn = owner_url(database).replace("+psycopg", "")
    with (
        psycopg.connect(dsn) as first,
        psycopg.connect(dsn, autocommit=True) as second,
        ThreadPoolExecutor(1) as pool,
    ):
        first.execute(add, [proposal["proposal_id"]])
        waiting = pool.submit(second.execute, close, [case_id])
        with pytest.raises(TimeoutError):
            waiting.result(timeout=0.5)
        first.rollback()
        assert waiting.result(timeout=5).rowcount == 1
        with pytest.raises(psycopg.errors.RaiseException, match="closed case cannot get a ticket"):
            first.execute(add, [proposal["proposal_id"]])


def test_nothing_is_closed_if_the_audit_event_fails(
    sign_in: SignIn, order: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    agent = sign_in(AGENT)
    ticket = with_ticket(agent, sign_in(REVIEWER), order)
    empty = new_case(agent, order)

    def fail(*args: object, **kwargs: object) -> None:
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr("resolveops_api.tickets.record_event", fail)
    assert close_ticket(agent, ticket["ticket_id"]).status_code == 500
    assert close_case(agent, empty).status_code == 500
    monkeypatch.undo()
    assert agent.get(f"/api/tickets/{ticket['ticket_id']}").json()["status"] == "open"
    assert agent.get(f"/api/cases/{empty}").json()["status"] == "open"

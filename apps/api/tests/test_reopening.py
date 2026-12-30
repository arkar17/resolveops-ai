"""Reopening a case: who may, what stays closed, and what a repeated or late request does."""

import secrets
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest
from fastapi.testclient import TestClient
from httpx2 import Response

from conftest import SignIn, app_url
from test_closing import FOREIGN_AGENT, close_case, close_ticket, events, with_ticket
from test_investigations import investigate_case, new_case
from test_proposals import (
    ADMIN,
    AGENT,
    REVIEWER,
    code,
    decide,
    order,
    proposed,
    role,
    submit,
    tickets,
)

__all__ = ["order"]  # A fixture.
WHY = "The customer wrote again."
CHANGES = ("UPDATE case_closures SET close_reason = 'x'", "DELETE FROM case_closures")


def reopen(client: TestClient, case_id: str, reason: str = WHY, key: str = "") -> Response:
    headers = {"Idempotency-Key": key} if key else {}
    return client.post(f"/api/cases/{case_id}/reopen", json={"reason": reason}, headers=headers)


def closures(client: TestClient, case_id: str) -> list[dict[str, str]]:
    items: list[dict[str, str]] = client.get(f"/api/cases/{case_id}/closures").json()["items"]
    return items


def test_a_reopened_case_keeps_its_history_and_starts_again(
    sign_in: SignIn, owner: psycopg.Connection, order: str
) -> None:
    agent, reviewer = sign_in(AGENT), sign_in(REVIEWER)
    first = with_ticket(agent, reviewer, order)
    case_id = first["case_id"]
    close_ticket(agent, first["ticket_id"])
    old_ticket = agent.get(f"/api/tickets/{first['ticket_id']}").json()
    closed = close_case(agent, case_id).json()
    assert closures(agent, case_id) == []

    case = reopen(agent, case_id, f"  {WHY} ").json()
    assert case["status"] == "open"
    assert [case[k] for k in ("closed_by", "closed_by_name", "closed_at", "close_reason")] == (
        [None] * 4
    )
    (kept,) = closures(reviewer, case_id)
    assert {k: kept[k] for k in ("closed_by", "closed_by_name", "closed_at", "close_reason")} == {
        k: closed[k] for k in ("closed_by", "closed_by_name", "closed_at", "close_reason")
    }
    assert (kept["reopened_by"], kept["reopened_by_name"]) == (AGENT, "Avery Lin")
    assert kept["reopen_reason"] == WHY
    assert events(agent, case_id)[-3:] == ["ticket.closed", "case.closed", "case.reopened"]
    event = agent.get(f"/api/cases/{case_id}/audit-events").json()["items"][0]
    assert (event["actor_id"], event["target_id"]) == (AGENT, case_id)

    # The old ticket stays closed, and the old investigation and approval cannot be used.
    assert agent.get(f"/api/tickets/{first['ticket_id']}").json() == old_ticket
    assert code(submit(agent, case_id, first["run_id"])) == (409, "case_not_ready")
    assert code(agent.get(f"/api/cases/{case_id}/reply-draft")) == (409, "not_investigated")
    assert decide(reviewer, first, "approve").json()["ticket_id"] == first["ticket_id"]
    assert tickets(owner, order) == 1

    run = investigate_case(agent, case_id).json()
    assert run["result"] == "eligible"
    assert agent.get(f"/api/cases/{case_id}/reply-draft").status_code == 200
    proposal = submit(agent, case_id, run["run_id"]).json()
    assert proposal["ticket_id"] is None and tickets(owner, order) == 1
    second = decide(reviewer, proposal, "approve").json()
    assert second["ticket_id"] != first["ticket_id"]
    listed = agent.get(f"/api/cases/{case_id}/tickets").json()["items"]
    assert [t["status"] for t in listed] == ["open", "closed"]


def test_a_repeated_old_investigation_does_not_count_as_a_new_one(
    sign_in: SignIn, order: str
) -> None:
    agent = sign_in(AGENT)
    case_id = new_case(agent, order)
    headers = {"Idempotency-Key": secrets.token_hex(16)}
    path = f"/api/cases/{case_id}/investigations"
    run = agent.post(path, headers=headers).json()
    close_case(agent, case_id)
    reopen(agent, case_id)
    assert agent.post(path, headers=headers).json()["run_id"] == run["run_id"]
    assert agent.get(f"/api/cases/{case_id}").json()["status"] == "open"
    assert code(submit(agent, case_id, run["run_id"])) == (409, "case_not_ready")


def test_only_agents_of_the_same_organization_can_reopen(
    sign_in: SignIn, owner: psycopg.Connection, order: str
) -> None:
    agent = sign_in(AGENT)
    case_id = new_case(agent, order)
    close_case(agent, case_id)
    for user, status in ((REVIEWER, 403), (ADMIN, 403), (FOREIGN_AGENT, 404)):
        assert reopen(sign_in(user), case_id).status_code == status
    foreign = sign_in(FOREIGN_AGENT)
    assert foreign.get(f"/api/cases/{case_id}/closures").status_code == 404
    missing = reopen(foreign, "case_does_not_exist").json()["error"]
    hidden = reopen(foreign, case_id).json()["error"]
    assert (missing["code"], missing["message"]) == (hidden["code"], hidden["message"])
    assert agent.get(f"/api/cases/{case_id}").json()["status"] == "closed"
    # Any agent of the organization may, not only the one who closed it.
    with role(owner, ADMIN, "support_agent"):
        assert reopen(sign_in(ADMIN), case_id).status_code == 200
    (kept,) = closures(agent, case_id)
    assert (kept["closed_by"], kept["reopened_by"]) == (AGENT, ADMIN)


def test_reopening_needs_a_reason_and_a_closed_case(sign_in: SignIn, order: str) -> None:
    agent = sign_in(AGENT)
    case_id = new_case(agent, order)
    assert code(reopen(agent, case_id)) == (409, "not_closed")
    waiting = proposed(agent, order)
    assert code(reopen(agent, waiting["case_id"])) == (409, "not_closed")
    close_case(agent, case_id)
    for body in ({}, {"reason": " "}, {"reason": "x" * 501}, {"reason": "x", "reopened_by": "y"}):
        assert agent.post(f"/api/cases/{case_id}/reopen", json=body).status_code == 422
    assert agent.get(f"/api/cases/{case_id}").json()["status"] == "closed"


@pytest.mark.parametrize("key", ["", "same-key-for-every-one"])
def test_a_repeated_reopening_changes_nothing(sign_in: SignIn, order: str, key: str) -> None:
    agent = sign_in(AGENT)
    case_id = new_case(agent, order)
    close_case(agent, case_id)
    key = key and key + secrets.token_hex(4)
    with ThreadPoolExecutor(6) as pool:
        replies = list(pool.map(lambda _: reopen(agent, case_id, key=key), range(6)))
    assert {r.status_code for r in replies} == {200}
    assert len({r.text for r in replies}) == 1
    assert events(agent, case_id).count("case.reopened") == 1
    assert len(closures(agent, case_id)) == 1
    other = reopen(agent, case_id, "Another reason", key)
    assert code(other) == (409, "key_reused" if key else "not_closed")


def test_two_people_reopen_at_once_and_one_wins(
    sign_in: SignIn, owner: psycopg.Connection, order: str
) -> None:
    agent = sign_in(AGENT)
    case_id = new_case(agent, order)
    close_case(agent, case_id)
    with role(owner, ADMIN, "support_agent"):
        clients = [agent, sign_in(ADMIN)]
        with ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(lambda c: reopen(c, case_id), clients))
    assert sorted(r.status_code for r in replies) == [200, 409]
    assert len(closures(agent, case_id)) == 1


def test_a_late_repeat_does_not_undo_what_happened_after_it(sign_in: SignIn, order: str) -> None:
    agent = sign_in(AGENT)
    case_id = new_case(agent, order)
    keys = [secrets.token_hex(16) for _ in range(4)]
    assert close_case(agent, case_id, key=keys[0]).json()["status"] == "closed"
    assert reopen(agent, case_id, key=keys[1]).json()["status"] == "open"
    # The browser sends the first closing again. The case stays open.
    assert close_case(agent, case_id, key=keys[0]).json()["status"] == "open"
    assert code(close_case(agent, case_id, "Other", keys[0])) == (409, "key_reused")
    # A new request with the same reason is a real second closing.
    assert close_case(agent, case_id, key=keys[2]).json()["status"] == "closed"
    assert reopen(agent, case_id, key=keys[1]).json()["status"] == "closed"
    assert reopen(agent, case_id, key=keys[3]).json()["status"] == "open"
    assert events(agent, case_id) == ["case.created"] + ["case.closed", "case.reopened"] * 2
    kept = closures(agent, case_id)
    assert len(kept) == 2 and kept[0]["closed_at"] > kept[1]["closed_at"]


def test_reopening_closing_and_investigating_at_once_stays_consistent(
    sign_in: SignIn, order: str
) -> None:
    agent = sign_in(AGENT)
    case_id = new_case(agent, order)
    for _ in range(5):
        assert close_case(agent, case_id).status_code == 200
        with ThreadPoolExecutor(3) as pool:
            opening = pool.submit(reopen, agent, case_id)
            looking = pool.submit(investigate_case, agent, case_id)
            closing = pool.submit(close_case, agent, case_id, "Another reason")
        assert opening.result().status_code == 200
        assert looking.result().status_code in {201, 409}
        assert closing.result().status_code in {200, 409}
        if agent.get(f"/api/cases/{case_id}").json()["status"] == "closed":
            reopen(agent, case_id, "Again")
    history = events(agent, case_id)
    assert history.count("case.closed") == history.count("case.reopened")
    assert len(closures(agent, case_id)) == history.count("case.reopened")


def test_the_database_repeats_the_rules_of_reopening(
    sign_in: SignIn, database: str, owner: psycopg.Connection, order: str
) -> None:
    agent = sign_in(AGENT)
    case_id = new_case(agent, order)
    close_case(agent, case_id)
    open_it = (
        "UPDATE cases SET status = %s, closed_by = NULL, close_reason = NULL, closed_at = NULL,"
        " closing_id = NULL WHERE case_id = %s"
    )
    # Not even the schema owner can skip the history.
    for status in ("open", "investigated"):
        with pytest.raises(psycopg.errors.RaiseException, match="closed case cannot change"):
            owner.execute(open_it, [status, case_id])
    add = (
        "INSERT INTO case_closures SELECT org_id, 'reopening_x', case_id, closing_id, closed_by,"
        " {reason}, closed_at, 'usr_agent_01', 'x', now() FROM cases WHERE case_id = %s"
    )
    with pytest.raises(psycopg.errors.RaiseException, match="not the current closure"):
        owner.execute(add.format(reason="'Another reason'"), [case_id])
    with psycopg.connect(app_url(database).replace("+psycopg", ""), autocommit=True) as app:
        app.execute("SELECT set_config('app.org_id', 'org_northstar', false)")
        for user, user_role in ((AGENT, "reviewer"), (ADMIN, "support_agent")):
            app.execute("SELECT set_config('app.user_id', %s, false)", [user])
            app.execute("SELECT set_config('app.role', %s, false)", [user_role])
            with pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level"):
                app.execute(add.format(reason="close_reason"), [case_id])
        for statement in CHANGES:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                app.execute(statement)
        app.execute("SELECT set_config('app.org_id', 'org_harborlight', false)")
        assert app.execute("SELECT count(*) FROM case_closures").fetchone() == (0,)
    reopen(agent, case_id)
    for statement in CHANGES:
        with pytest.raises(psycopg.errors.RaiseException, match="history cannot change"):
            owner.execute(statement)


def test_a_case_that_was_closed_before_this_version_can_be_reopened(
    sign_in: SignIn, owner: psycopg.Connection, order: str
) -> None:
    agent = sign_in(AGENT)
    case_id = new_case(agent, order)
    owner.execute(
        "UPDATE cases SET status = 'closed', closed_by = 'usr_agent_01', closed_at = now(),"
        " close_reason = 'Old' WHERE case_id = %s",
        [case_id],
    )
    assert reopen(agent, case_id).json()["status"] == "open"
    assert closures(agent, case_id)[0]["close_reason"] == "Old"


def test_nothing_is_reopened_if_the_audit_event_fails(
    sign_in: SignIn, order: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    agent = sign_in(AGENT)
    case_id = new_case(agent, order)
    closed = close_case(agent, case_id).json()

    def fail(*args: object, **kwargs: object) -> None:
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr("resolveops_api.tickets.record_event", fail)
    assert reopen(agent, case_id).status_code == 500
    monkeypatch.undo()
    assert agent.get(f"/api/cases/{case_id}").json() == closed
    assert closures(agent, case_id) == []

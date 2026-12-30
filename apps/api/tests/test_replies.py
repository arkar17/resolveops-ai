"""The draft of a reply: what it may say, and that it is never stored."""

import re
from dataclasses import replace
from datetime import datetime
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from psycopg.sql import SQL, Identifier

from conftest import SignIn
from resolveops_api.commerce import CommerceRecords
from resolveops_api.eligibility import Records
from resolveops_api.records import (
    EventType,
    FulfilmentStatus,
    Lookup,
    LookupStatus,
    found,
)
from resolveops_api.replies import EVENT_TEXT, Reply, draft_reply
from test_eligibility import (
    CASE_1,
    CASE_2,
    CASE_3,
    DELIVERED,
    PICKUP,
    paid,
    with_events,
    with_order,
)
from test_investigations import investigate_case, new_case
from test_proposals import AGENT, REVIEWER, add_event, code, decide, order, proposed

__all__ = ["order"]  # A fixture.
NOW = datetime.fromisoformat("2026-03-13T10:00:00+08:00")


def write(case: Records, **changes: Any) -> Reply:
    reply = draft_reply(case, "Asia/Singapore", NOW, **changes)
    assert reply is not None
    return reply


def draft(client: TestClient, case_id: str) -> Response:
    return client.get(f"/api/cases/{case_id}/reply-draft")


def test_a_late_order() -> None:
    reply = write(CASE_1)
    assert reply.text == (
        "Hello,\n\n"
        "Thank you for contacting us about order NS-1001.\n\n"
        "The latest update that we have is from 4 March 2026: the parcel left a facility.\n\n"
        "The planned delivery date was 6 March 2026. We are sorry for the delay, and we are "
        "checking what happened.\n\n"
        "If you have any questions, please reply to this message.\n\n"
        "Kind regards,\nCustomer Support"
    )
    assert reply.sources == ["delivery_event:dev_03-04T06:30", "order:NS-1001"]
    assert reply == write(CASE_1)  # Always the same words.
    early = draft_reply(CASE_1, "Asia/Singapore", datetime.fromisoformat("2026-03-06T23:59+08:00"))
    assert early and "delay" not in early.text and "planned" not in early.text


DELIVERED_STATUS = with_order(CASE_1, status=FulfilmentStatus.DELIVERED)
SITUATIONS = {
    "late": CASE_1,
    "hold": CASE_2,
    "conflict": CASE_3,
    "cancelled": with_order(CASE_1, status=FulfilmentStatus.CANCELLED),
    "cancelled conflict": with_order(CASE_3, status=FulfilmentStatus.CANCELLED),
    "unsupported delivery": with_events(DELIVERED_STATUS, PICKUP),
    "delivered": with_events(DELIVERED_STATUS, PICKUP, DELIVERED),
    "label only": with_events(CASE_1, ("03-02T16:40", "label_created")),
    "no events": with_events(CASE_1),
    "failed payment": replace(CASE_1, payment=found(paid("NS-1001", "failed"))),
    "held after pickup": with_order(CASE_1, status=FulfilmentStatus.ON_HOLD),
    "no payment record": replace(CASE_1, payment=Lookup(LookupStatus.NOT_FOUND)),
}


@pytest.mark.parametrize("name", SITUATIONS)
@pytest.mark.parametrize("ticket_open", [False, True])
def test_every_draft_follows_the_communication_policy(name: str, ticket_open: bool) -> None:
    text = write(SITUATIONS[name], ticket_open=ticket_open).text
    # No promises, and nothing internal.
    for word in ("refund", "compensat", "will ", "guarantee", "ticket", "reviewer", "approv"):
        assert word not in text.lower(), word
    assert not re.search(r"POL-|tkt_|dev_|pay_|case_|Hub|Warehouse|Avery", text)
    # Only a delivery that the records agree on is stated.
    assert ("was delivered" in text) == (name == "delivered")
    assert "lost" not in text
    # Something is missing in every one of these, except in a plain cancellation.
    assert ("checking" in text) == (name != "cancelled")
    # An investigation is mentioned only when its ticket exists.
    assert ("opened an investigation" in text) == ticket_open


def test_what_each_situation_says() -> None:
    def says(name: str) -> str:
        return write(SITUATIONS[name]).text

    assert "not been released for delivery, because the payment is not confirmed" in says("hold")
    assert "do not agree with each other" in says("conflict")
    assert "do not agree with each other" in says("cancelled conflict")
    assert "this order is cancelled" in says("cancelled")
    assert "do not have a confirmed delivery on record" in says("unsupported delivery")
    assert "delivered on 5 March 2026" in says("delivered")
    assert "do not have a proof of delivery" in says("delivered")
    for name in ("label only", "no events"):
        assert "do not have a confirmation yet that a carrier has the parcel" in says(name)
    # The parcel is with a carrier, so nobody may say that it was never released.
    assert "released" not in says("failed payment")
    assert "on hold in our records" in says("held after pickup")
    # During a hold, the planned date is not active.
    for name in ("hold", "failed payment", "held after pickup"):
        assert "planned delivery date" not in says(name)


def test_every_event_has_a_text_except_the_delivery() -> None:
    assert set(EventType) - set(EVENT_TEXT) == {EventType.DELIVERED}


def test_without_an_order_there_is_no_draft() -> None:
    missing: Lookup[Any] = Lookup(LookupStatus.NOT_FOUND)
    assert draft_reply(Records(missing, missing, missing), "Asia/Singapore", NOW) is None


def test_a_draft_needs_an_investigation_that_is_still_right(
    sign_in: SignIn, owner: psycopg.Connection, order: str
) -> None:
    agent = sign_in(AGENT)
    case_id = new_case(agent, order)
    assert code(draft(agent, case_id)) == (409, "not_investigated")
    run = investigate_case(agent, case_id).json()
    first = draft(agent, case_id).json()
    assert first["run_id"] == run["run_id"]
    assert order in first["text"]
    # Everything it says is based on evidence of the investigation.
    assert set(first["sources"]) <= {e["source_id"] for e in run["evidence"]}
    add_event(order, "departed_facility", "2026-03-05")
    assert code(draft(agent, case_id)) == (409, "facts_changed")
    investigate_case(agent, case_id)
    assert "from 5 March 2026" in draft(agent, case_id).json()["text"]


def test_an_investigation_is_mentioned_only_while_a_ticket_is_open(
    sign_in: SignIn, order: str
) -> None:
    agent = sign_in(AGENT)
    proposal = proposed(agent, order)
    path = proposal["case_id"]
    assert "opened an investigation" not in draft(agent, path).json()["text"]
    ticket = decide(sign_in(REVIEWER), proposal, "approve").json()["ticket_id"]
    text = draft(agent, path).json()["text"]
    assert "opened an investigation" in text and ticket not in text
    closing = {"outcome": "resolved", "reason": "Found"}
    agent.post(f"/api/tickets/{ticket}/close", json=closing)
    assert "opened an investigation" not in draft(agent, path).json()["text"]


def test_a_silent_system_gives_no_draft(
    sign_in: SignIn, order: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    agent = sign_in(AGENT)
    case_id = new_case(agent, order)
    investigate_case(agent, case_id)
    silent = Lookup[Any](LookupStatus.UNAVAILABLE)
    monkeypatch.setattr(CommerceRecords, "delivery_events", lambda *_: silent)
    assert code(draft(agent, case_id)) == (503, "records_unavailable")


def test_only_agents_of_the_organization_get_a_draft_and_nothing_is_stored(
    sign_in: SignIn, owner: psycopg.Connection, order: str
) -> None:
    agent = sign_in(AGENT)
    case_id = new_case(agent, order)
    investigate_case(agent, case_id)

    def rows() -> list[Any]:
        names = owner.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        return [
            owner.execute(SQL("SELECT count(*) FROM {}").format(Identifier(name))).fetchone()
            for (name,) in sorted(names.fetchall())
        ]

    before = rows()
    assert draft(agent, case_id).status_code == 200
    assert rows() == before
    # There is no way to send a text to the API.
    assert agent.post(f"/api/cases/{case_id}/reply-draft", json={"text": "x"}).status_code == 405
    for user, status in (("usr_reviewer_01", 403), ("usr_admin_01", 403), ("usr_hl_agent_01", 404)):
        assert draft(sign_in(user), case_id).status_code == status

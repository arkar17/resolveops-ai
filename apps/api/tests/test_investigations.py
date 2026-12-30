"""The workflow on the sample orders, and the saved result."""

import secrets
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import datetime
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from commerce_service import SECRET, commerce
from conftest import ORIGIN, SignIn, app_url, owner_url, prepare, settings_for
from resolveops_api.commerce import CommerceClient
from resolveops_api.db import Database
from resolveops_api.eligibility import InvestigationType, Result
from resolveops_api.main import create_app
from resolveops_api.permissions import Role
from resolveops_api.policy_rules import DelayParameters, HoldParameters, Policies, load_policies
from resolveops_api.records import Lookup, LookupStatus, RecordTools
from resolveops_api.workflow import Investigation, Request, investigate
from test_documents import act, upload

ORG = "org_northstar"


def at(text: str) -> datetime:
    return datetime.fromisoformat(f"{text}:00+08:00")


@pytest.fixture(scope="module")
def app_database(make_database: Callable[[], str]) -> Iterator[Database]:
    opened = Database(app_url(prepare(make_database())))
    yield opened
    opened.engine.dispose()


def tools_for(org_id: str) -> RecordTools:
    return CommerceClient(commerce().url, SECRET, 10).for_organization(org_id)


def look(
    database: Database,
    order_id: str,
    now: str = "2026-12-30T10:00",
    org_id: str = ORG,
    change_tools: Callable[[RecordTools], RecordTools] = lambda tools: tools,
    change_policies: Callable[[Policies], Policies] = lambda policies: policies,
    open_tickets: dict[InvestigationType, str] | None = None,
) -> Investigation:
    with database.transaction(org_id=org_id, role="support_agent") as db:
        policies = load_policies(db, org_id, Role.SUPPORT_AGENT, at(now))
        return investigate(
            Request(org_id, order_id, "Asia/Singapore", at(now)),
            change_tools(tools_for(org_id)),
            change_policies(policies),
            open_tickets or {},
        )


def sources(result: Investigation) -> set[str]:
    return {e.source_id for e in result.explanation.evidence}


def texts(result: Investigation) -> str:
    shown = result.explanation
    return " ".join([f.text for f in shown.findings] + [g.description for g in shown.gaps])


def test_case_1_uses_the_policy_in_force_and_not_the_one_of_the_order_date(
    app_database: Database,
) -> None:
    result = look(app_database, "NS-1001", "2026-03-13T10:00")
    found, shown = result.eligibility, result.explanation
    assert (found.result, found.investigation_type) == (Result.ELIGIBLE, "carrier_delay")
    assert (found.business_days_late, shown.outcome) == (4, "supported")
    assert result.policy_versions == ["POL-DELAY@2", "POL-HOLD@1"]
    assert {
        "order:NS-1001",
        "payment:pay_1001",
        "delivery_event:dev_1001_1",
        "delivery_event:dev_1001_3",
        "POL-DELAY@2#2",
        "POL-DELAY@2#3",
    } <= sources(result)
    assert [g.kind for g in shown.gaps] == ["missing"]
    assert shown.draft_summary and "4 complete business days" in shown.draft_summary
    # Under version 1 the threshold was 5 days.
    before = look(app_database, "NS-1001", "2026-02-28T10:00")
    assert before.policy_versions[0] == "POL-DELAY@1"


def test_case_2_is_a_hold_and_not_a_delay(app_database: Database) -> None:
    result = look(app_database, "NS-1002", "2026-03-16T14:00")
    found, shown = result.eligibility, result.explanation
    assert (found.result, found.reason, shown.outcome) == (
        Result.NOT_ELIGIBLE,
        "on_hold",
        "supported",
    )
    assert {"POL-HOLD@1#1", "POL-HOLD@1#2", "delivery_events:NS-1002"} <= sources(result)
    assert "gives no reason" in shown.gaps[0].description
    assert shown.draft_summary is None


def test_case_3_shows_both_sides_and_chooses_neither(app_database: Database) -> None:
    result = look(app_database, "NS-1003", "2026-03-13T16:00")
    found, shown = result.eligibility, result.explanation
    assert (found.investigation_type, found.business_days_late) == ("record_conflict", 0)
    assert (found.result, shown.outcome) == (Result.ELIGIBLE, "partial")
    conflict = next(f for f in shown.findings if "is followed by" in f.text)
    cited = [e.source_id for e in shown.evidence if e.evidence_id in conflict.evidence_ids]
    assert sorted(cited) == ["delivery_event:dev_1003_4", "delivery_event:dev_1003_5"]
    assert "POL-DELAY@2#4" in sources(result)
    assert [g.kind for g in shown.gaps] == ["missing", "conflict"]


@pytest.mark.parametrize(
    ("order_id", "result", "reason", "passage"),
    [
        ("NS-1004", "not_eligible", "order_cancelled", "POL-DELAY@3#3"),
        ("NS-1005", "undetermined", "delivery_not_supported", "POL-DELAY@3#4"),
        ("NS-1006", "not_eligible", "conditions_not_met", "POL-DELAY@3#1"),
        # A hold, but version 2 of the hold policy does not forbid this ticket type.
        ("NS-1007", "eligible", "record_conflict", "POL-DELAY@3#4"),
    ],
)
def test_the_owner_decisions_with_the_policies_of_today(
    app_database: Database, order_id: str, result: str, reason: str, passage: str
) -> None:
    found = look(app_database, order_id)
    assert (found.eligibility.result, found.eligibility.reason) == (result, reason)
    assert found.policy_versions == ["POL-DELAY@3", "POL-HOLD@2"]
    assert passage in sources(found)


def test_every_finding_has_evidence_and_every_quote_is_the_stored_passage(
    app_database: Database,
) -> None:
    for number in range(1001, 1008):
        shown = look(app_database, f"NS-{number}").explanation
        ids = [e.evidence_id for e in shown.evidence]
        assert len(ids) == len(set(ids))
        for finding in shown.findings:
            assert finding.evidence_ids and set(finding.evidence_ids) <= set(ids), finding.text
        with app_database.transaction(org_id=ORG, role="support_agent") as db:
            policies = load_policies(db, ORG, Role.SUPPORT_AGENT, at("2026-12-30T10:00"))
        stored = {
            p.passage_id: p.text
            for policy in (policies.delay, policies.hold)
            if policy
            for p in policy.passages.values()
        }
        for item in shown.evidence:
            if item.kind == "policy_passage":
                assert item.quote == stored[item.source_id]


class Broken:
    """The delivery system does not answer. Everything else works."""

    def __init__(self, inner: RecordTools, status: LookupStatus) -> None:
        self.inner, self.status = inner, status
        self.order, self.payment = inner.order, inner.payment

    def delivery_events(self, order_id: str) -> Lookup[Any]:
        return Lookup(self.status)


@pytest.mark.parametrize("status", [LookupStatus.UNAVAILABLE, LookupStatus.INVALID])
def test_a_silent_system_is_never_reported_as_no_events(
    app_database: Database, status: LookupStatus
) -> None:
    result = look(app_database, "NS-1001", change_tools=lambda tools: Broken(tools, status))
    assert result.source_failed and result.eligibility.result == Result.UNDETERMINED
    assert result.explanation.outcome == "partial"
    assert [g.kind for g in result.explanation.gaps] == ["source_unavailable"]
    assert "no events" not in texts(result) and "delivery system" in texts(result)
    # What could be read is still shown.
    assert {"order:NS-1001", "payment:pay_1001"} <= sources(result)


def test_an_unknown_order_gives_no_findings(app_database: Database) -> None:
    for org_id, order_id in ((ORG, "NS-9999"), ("org_harborlight", "NS-1001")):
        result = look(app_database, order_id, org_id=org_id)
        assert (result.eligibility.result, result.explanation.outcome) == (
            Result.UNDETERMINED,
            "abstained",
        )
        assert not result.explanation.findings and not result.explanation.evidence


def test_during_a_hold_the_conflict_policy_must_allow_the_ticket(app_database: Database) -> None:
    allowed = look(app_database, "NS-1007")
    quotes = {e.source_id: e.quote or "" for e in allowed.explanation.evidence}
    assert allowed.eligibility.investigation_type == "record_conflict"
    assert "also allows one while a payment holds the order" in quotes["POL-DELAY@3#4"]

    def silent(policies: Policies) -> Policies:
        assert policies.delay and isinstance(policies.delay.rules, DelayParameters)
        rules = policies.delay.rules.model_copy(update={"conflict_ticket_during_hold": False})
        return replace(policies, delay=replace(policies.delay, rules=rules))

    refused = look(app_database, "NS-1007", change_policies=silent)
    assert refused.eligibility.reason == "conflict_ticket_not_allowed_on_hold"
    assert refused.explanation.draft_summary is None
    assert "does not explicitly allow a ticket for that" in texts(refused)
    assert "POL-DELAY@3#4" in sources(refused)


def test_a_rule_that_a_version_does_not_state_is_not_permitted() -> None:
    rules = DelayParameters.model_validate({"delay_threshold_business_days": 3, "sections": {}})
    assert not rules.conflict_ticket_allowed
    assert not rules.conflict_ticket_during_hold
    assert not rules.conflict_ticket_when_cancelled


def test_policies_without_confirmed_rules_never_permit_a_ticket(app_database: Database) -> None:
    def without(policy: str) -> Callable[[Policies], Policies]:
        def change(policies: Policies) -> Policies:
            return replace(policies, **{policy: replace(getattr(policies, policy), rules=None)})

        return change

    delay = look(app_database, "NS-1001", change_policies=without("delay"))
    assert (delay.eligibility.result, delay.eligibility.reason) == (
        Result.UNDETERMINED,
        "no_delay_rule",
    )
    assert "nobody has confirmed its rule values" in texts(delay)
    hold = look(app_database, "NS-1007", change_policies=without("hold"))
    assert hold.eligibility.reason == "hold_rule_unknown"
    # An earlier policy blocks both types, because its text says so.
    earlier = look(
        app_database,
        "NS-1007",
        change_policies=lambda p: replace(
            p,
            hold=p.hold
            and replace(
                p.hold,
                rules=HoldParameters(
                    sections={"tickets": "2"}, blocked_ticket_types=list(InvestigationType)
                ),
            ),
        ),
    )
    assert earlier.eligibility.reason == "on_hold"
    # Harborlight has a policy, but no confirmed values and no hold policy.
    other = look(app_database, "HL-2001", org_id="org_harborlight")
    assert (other.eligibility.reason, other.policy_versions) == ("no_delay_rule", ["POL-DELAY@1"])
    nothing = look(app_database, "NS-1001", "2025-01-01T10:00")
    assert "No delivery-delay policy is in force" in texts(nothing)


def test_the_facts_hash_follows_the_facts_and_not_the_time(app_database: Database) -> None:
    first = look(app_database, "NS-1001")
    assert look(app_database, "NS-1001", "2026-12-31T10:00").facts_hash == first.facts_hash
    changed = [
        look(app_database, "NS-1001", "2026-12-29T10:00"),  # Other policy versions.
        look(app_database, "NS-1001", open_tickets={InvestigationType.CARRIER_DELAY: "tkt_1"}),
        look(
            app_database,
            "NS-1001",
            change_tools=lambda tools: Broken(tools, LookupStatus.UNAVAILABLE),
        ),
    ]
    assert first.facts_hash not in {c.facts_hash for c in changed}


# --- Through the API ---


def investigate_case(client: TestClient, case_id: str, key: str | None = None) -> Any:
    headers = {"Idempotency-Key": key or secrets.token_hex(16)}
    return client.post(f"/api/cases/{case_id}/investigations", headers=headers)


def new_case(client: TestClient, order_id: str) -> str:
    body = {"order_id": order_id, "customer_question": "Where is it?"}
    response = client.post("/api/cases", json=body)
    assert response.status_code == 201, response.text
    case_id: str = response.json()["case_id"]
    return case_id


def test_an_investigation_is_saved_once_and_audited(sign_in: SignIn) -> None:
    agent, reviewer = sign_in("usr_agent_01"), sign_in("usr_reviewer_01")
    case_id = new_case(agent, "NS-1003")
    latest = f"/api/cases/{case_id}/investigations/latest"
    assert (agent.get(latest).status_code, agent.get(latest).json()) == (200, None)
    key = secrets.token_hex(16)
    first, again = investigate_case(agent, case_id, key), investigate_case(agent, case_id, key)
    assert (first.status_code, again.json()) == (201, first.json())
    assert reviewer.get(latest).json() == first.json()
    assert agent.get(f"/api/cases/{case_id}").json()["status"] == "investigated"
    events = agent.get(f"/api/cases/{case_id}/audit-events").json()["items"]
    done = [e for e in events if e["event_type"] == "investigation.completed"]
    assert len(done) == 1 and done[0]["details"]["reason"] == "record_conflict"
    # A second investigation is a new record, and the first one stays.
    second = investigate_case(agent, case_id).json()
    assert second["run_id"] != first.json()["run_id"]
    assert agent.get(latest).json()["run_id"] == second["run_id"]
    elsewhere = investigate_case(agent, new_case(agent, "NS-1001"), key)
    assert (elsewhere.status_code, elsewhere.json()["error"]["code"]) == (409, "key_reused")


def test_only_agents_of_the_organization_can_investigate(sign_in: SignIn) -> None:
    for user, status in (
        ("usr_reviewer_01", 403),
        ("usr_admin_01", 403),
        ("usr_hl_agent_01", 404),
    ):
        client = sign_in(user)
        assert investigate_case(client, "case_0001").status_code == status
    foreign = sign_in("usr_hl_agent_01")
    assert foreign.get("/api/cases/case_0001/investigations/latest").status_code == 404


def test_saved_investigations_cannot_be_changed(database: str) -> None:
    with psycopg.connect(app_url(database).replace("+psycopg", ""), autocommit=True) as app:
        for statement in ("UPDATE investigations SET result = 'eligible'", "DELETE FROM cases"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                app.execute(statement)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            app.execute("UPDATE cases SET customer_question = 'x'")


def test_a_version_without_confirmed_rules_permits_no_ticket(
    make_database: Callable[[], str],
) -> None:
    """Such versions can exist from before publishing asked for the values."""
    name = prepare(make_database())
    app = create_app(settings_for(name))
    with TestClient(app, headers={"Origin": ORIGIN}) as client:
        client.post("/api/dev-auth/sign-in", json={"user_id": "usr_admin_01"})
        assert act(client, "POL-DELAY", 3, "withdraw").status_code == 200
        text = b"## 1. Rule\nWait 1 day.\n"
        uploaded = upload(client, "POL-DELAY", text, first_day="2026-12-30", audience=None)
        assert uploaded.json()["version"] == 4
        with psycopg.connect(owner_url(name).replace("+psycopg", ""), autocommit=True) as db:
            db.execute("ALTER TABLE policy_versions DISABLE TRIGGER keep_rule_values")
            db.execute(
                "UPDATE policy_versions SET status = 'published', published_at = now()"
                " WHERE org_id = 'org_northstar' AND policy_id = 'POL-DELAY' AND version = 4"
            )
            db.execute("ALTER TABLE policy_versions ENABLE TRIGGER keep_rule_values")
        client.post("/api/dev-auth/sign-in", json={"user_id": "usr_agent_01"})
        result = investigate_case(client, "case_0001").json()
        client.post("/api/dev-auth/sign-in", json={"user_id": "usr_admin_01"})
        # It can still be withdrawn, and so be replaced.
        assert act(client, "POL-DELAY", 4, "withdraw").status_code == 200
    app.state.database.engine.dispose()
    assert (result["result"], result["reason"]) == ("undetermined", "no_delay_rule")
    assert result["policy_versions"][0] == "POL-DELAY@4"
    assert "nobody has confirmed its rule values" in result["gaps"][0]["description"]

"""Publishing a policy that decides about tickets needs rule values that fit its text."""

from collections.abc import Callable, Iterator
from importlib.resources import files
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from conftest import ORIGIN, app_url, owner_url, prepare, settings_for
from resolveops_api.chunking import chunk
from resolveops_api.errors import ApiError
from resolveops_api.main import create_app
from resolveops_api.policy_rules import confirm_rules
from resolveops_api.seed_data import NEW_POLICY_VERSIONS, SEED_POLICIES
from test_documents import act, new_id, upload
from test_investigations import investigate_case, new_case

DELAY_TEXT = b"""## 1. Counting
Count complete business days.

## 2. Threshold
A ticket is possible after 5 complete business days.

## 3. Conflicts
A record-conflict ticket is allowed when records contradict each other.
"""
DELAY = {
    "delay_threshold_business_days": 5,
    "conflict_ticket_allowed": True,
    "sections": {"counting": "1", "threshold": "2", "conflict": "3"},
}
HOLD = {"blocked_ticket_types": ["carrier_delay"], "sections": {"release": "1", "tickets": "2"}}
SECTIONS = {"1": "Count business days.", "2": "Wait five business days.", "3": "Conflicts."}


def test_correct_values_are_stored_completely() -> None:
    stored = confirm_rules("POL-DELAY", DELAY, SECTIONS)
    assert stored == DELAY | {
        "conflict_ticket_during_hold": False,
        "conflict_ticket_when_cancelled": False,
    }
    assert confirm_rules("POL-HOLD", HOLD, SECTIONS) == HOLD
    assert confirm_rules("POL-HOLD", HOLD | {"blocked_ticket_types": []}, SECTIONS)
    assert confirm_rules("POL-COMMS", None, SECTIONS) is None


@pytest.mark.parametrize(
    ("policy_id", "values", "error", "message"),
    [
        ("POL-DELAY", None, "rule_values_required", "Confirm its rule values"),
        ("POL-HOLD", None, "rule_values_required", "Confirm its rule values"),
        ("POL-COMMS", {}, "rule_values_not_used", "does not use"),
        ("POL-DELAY", {}, "invalid_rule_values", "delay_threshold_business_days"),
        ("POL-DELAY", HOLD, "invalid_rule_values", "blocked_ticket_types"),
        ("POL-DELAY", DELAY | {"delay_threshold_business_days": "5"}, "invalid_rule_values", "int"),
        ("POL-DELAY", DELAY | {"delay_threshold_business_days": -1}, "invalid_rule_values", "0"),
        ("POL-DELAY", DELAY | {"conflict_ticket_allowed": "yes"}, "invalid_rule_values", "bool"),
        ("POL-DELAY", DELAY | {"other": 1}, "invalid_rule_values", "other"),
        # The number must be in the text, as digits or as a word, and not inside another number.
        ("POL-DELAY", DELAY | {"delay_threshold_business_days": 3}, "invalid_rule_values", "3"),
        ("POL-DELAY", DELAY | {"sections": {"threshold": "2"}}, "invalid_rule_values", "counting"),
        (
            "POL-DELAY",
            DELAY | {"sections": {"counting": "1", "threshold": "9", "conflict": "3"}},
            "invalid_rule_values",
            "no section for “threshold”",
        ),
        (
            "POL-DELAY",
            DELAY | {"sections": {"counting": "1", "threshold": "2"}},
            "invalid_rule_values",
            "permits record-conflict",
        ),
        (
            "POL-DELAY",
            DELAY | {"sections": {**DELAY["sections"], "x": "1"}},  # type: ignore[dict-item]
            "invalid_rule_values",
            "unknown rule",
        ),
        (
            "POL-DELAY",
            DELAY | {"conflict_ticket_allowed": False, "conflict_ticket_during_hold": True},
            "invalid_rule_values",
            "general permission",
        ),
        ("POL-HOLD", HOLD | {"blocked_ticket_types": ["x"]}, "invalid_rule_values", "blocked"),
        ("POL-HOLD", HOLD | {"sections": {"release": "1"}}, "invalid_rule_values", "tickets"),
    ],
)
def test_wrong_values_are_refused(
    policy_id: str, values: dict[str, Any] | None, error: str, message: str
) -> None:
    with pytest.raises(ApiError) as refused:
        confirm_rules(policy_id, values, SECTIONS)
    assert (refused.value.status, refused.value.code) == (422, error)
    assert message in refused.value.message


def test_the_sample_policies_would_pass_the_same_check() -> None:
    checked = 0
    for policy in SEED_POLICIES + NEW_POLICY_VERSIONS:
        if policy.rules is None:
            continue
        path = files("resolveops_api") / "seed_corpus" / policy.org_id / policy.filename
        text = path.read_text(encoding="utf-8")
        sections = {c.section: text[c.start : c.end] for c in chunk(text, "markdown")}
        assert confirm_rules(policy.policy_id, policy.rules, sections)
        checked += 1
    assert checked == 5


@pytest.fixture
def own(make_database: Callable[[], str]) -> Iterator[tuple[str, TestClient]]:
    """A database for each test, because these change the policies in force."""
    name = prepare(make_database())
    app = create_app(settings_for(name))
    with TestClient(app, headers={"Origin": ORIGIN}) as client:
        enter(client, "usr_admin_01")
        yield name, client
    app.state.database.engine.dispose()


def enter(client: TestClient, user_id: str) -> None:
    client.post("/api/dev-auth/sign-in", json={"user_id": user_id})


def publish(client: TestClient, policy_id: str, version: int, values: Any) -> Any:
    path = f"/api/documents/{policy_id}/versions/{version}/publish"
    return client.post(path, json={"rule_parameters": values})


def test_an_admin_publishes_new_rules_and_investigations_use_them(
    own: tuple[str, TestClient],
) -> None:
    name, client = own
    path = "/api/documents/POL-DELAY/versions"
    before = {n: client.get(f"{path}/{n}").json() for n in (1, 2, 3)}
    # Both start on the same day, so version 3 must go first.
    act(client, "POL-DELAY", 3, "withdraw")
    upload(client, "POL-DELAY", DELAY_TEXT, first_day="2026-12-30", audience=None)
    draft = client.get(f"{path}/4").json()
    assert (draft["decides_about_tickets"], draft["rule_parameters"]) == (True, None)

    # Without values, or with wrong ones, it stays a draft and nothing else changes.
    for values in (None, {}, DELAY | {"delay_threshold_business_days": 3}):
        assert publish(client, "POL-DELAY", 4, values).status_code == 422
    assert act(client, "POL-DELAY", 4, "publish").json()["error"]["code"] == "rule_values_required"
    assert client.get(f"{path}/4").json() == draft
    assert publish(client, "POL-DELAY", 4, DELAY).status_code == 200
    published = client.get(f"{path}/4").json()
    assert published["rule_parameters"]["delay_threshold_business_days"] == 5
    assert published["source_hash"] == draft["source_hash"]
    again = publish(client, "POL-DELAY", 4, DELAY | {"delay_threshold_business_days": 9})
    assert again.json()["error"]["code"] == "not_a_draft"

    # Earlier versions and their values are as before, apart from the withdrawal.
    for number in (1, 2):
        assert client.get(f"{path}/{number}").json() == before[number]
    third = client.get(f"{path}/3").json()
    assert third["rule_parameters"] == before[3]["rule_parameters"]
    assert third["source_text"] == before[3]["source_text"]
    events = client.get("/api/audit-events?limit=100").json()["items"]
    ours = [e for e in events if e["target_id"] == "POL-DELAY@4"]
    assert [e["event_type"] for e in ours] == ["document.published", "document.uploaded"]
    assert ours[0]["actor_id"] == "usr_admin_01"
    assert ours[0]["details"]["rule_parameters"] == published["rule_parameters"]

    enter(client, "usr_agent_01")
    result = investigate_case(client, "case_0001").json()
    assert (result["result"], result["policy_versions"][0]) == ("eligible", "POL-DELAY@4")
    assert "At least 5 complete business days" in str(result["conditions"])
    # The new text allows conflict tickets, but says nothing about a payment hold.
    held = investigate_case(client, new_case(client, "NS-1007")).json()
    assert held["reason"] == "conflict_ticket_not_allowed_on_hold"
    # Agents can read the values, and cannot publish.
    assert client.get(f"{path}/4").json()["rule_parameters"]
    assert publish(client, "POL-DELAY", 4, DELAY).status_code == 403


def test_other_policies_are_published_as_before(own: tuple[str, TestClient]) -> None:
    _, client = own
    policy_id = new_id()
    upload(client, policy_id)
    assert publish(client, policy_id, 1, DELAY).json()["error"]["code"] == "rule_values_not_used"
    assert act(client, policy_id, 1, "publish").status_code == 200
    version = client.get(f"/api/documents/{policy_id}/versions/1").json()
    assert (version["decides_about_tickets"], version["rule_parameters"]) == (False, None)


def test_the_database_keeps_rule_values(own: tuple[str, TestClient]) -> None:
    name, client = own
    upload(client, "POL-DELAY", DELAY_TEXT, first_day="2027-06-01", audience=None)
    here = " WHERE org_id = 'org_northstar' AND policy_id = 'POL-DELAY' AND version = "
    dsn = app_url(name).replace("+psycopg", "")
    with psycopg.connect(dsn, autocommit=True) as app:
        app.execute("SELECT set_config('app.org_id', 'org_northstar', false)")
        app.execute("SELECT set_config('app.role', 'admin', false)")
        for number in (3, 4):  # Published, and a draft that stays a draft.
            with pytest.raises(psycopg.errors.RaiseException, match="rule values cannot change"):
                app.execute(f"UPDATE policy_versions SET rule_parameters = '{{}}'{here}{number}")
        with pytest.raises(psycopg.errors.RaiseException, match="needs rule values"):
            app.execute(
                f"UPDATE policy_versions SET status = 'published', published_at = now(){here}4"
            )
    with (
        psycopg.connect(owner_url(name).replace("+psycopg", ""), autocommit=True) as db,
        pytest.raises(psycopg.errors.RaiseException, match="rule values cannot change"),
    ):
        db.execute(f"UPDATE policy_versions SET rule_parameters = NULL{here}3")

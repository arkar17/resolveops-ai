"""The experimental explanations. No model is loaded: the model server is always fake."""

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import resolveops_api
from conftest import ORIGIN, SignIn, settings_for
from resolveops_api.explanations import QUESTIONS, Explanation, Status, explain_rule
from resolveops_api.generation import Generator
from resolveops_api.local_provider import LocalGenerator
from resolveops_api.main import create_app
from resolveops_api.retrieval import RetrievedPassage
from test_answers import passage
from test_documents import act
from test_investigations import investigate_case, new_case
from test_local_eval import adapter, reply

HOLD = (
    "An order on hold is not a delivery delay, and a carrier-delay ticket must not be created "
    "for it."
)
THRESHOLD = (
    "An order is eligible for a carrier-delay investigation when its payment is captured, it has "
    "been handed to a carrier, it has no delivered event, and at least 3 complete business days "
    "have passed since the promised delivery date."
)


def generated(*texts: str, direct: str = "no", quote: str = HOLD, **changes: Any) -> str:
    claims = [
        {"text": t, "citations": [{"passage_id": "POL-HOLD@2#2", "quote": quote}]} for t in texts
    ]
    body = {"outcome": "answered", "direct_answer": direct, "claims": claims}
    return json.dumps(body | {"missing_information": []} | changes)


def rule(text: str = HOLD) -> list[RetrievedPassage]:
    return [passage("POL-HOLD@2#2", text)]


def granite(output: str) -> LocalGenerator:
    """The real adapter for Granite, with a fake server behind it."""
    return adapter(lambda _: reply(output))


def on_hold(generator: Generator) -> Explanation:
    return explain_rule(generator, "on_hold", rule())


def test_a_checked_answer_of_the_local_model_is_an_explanation() -> None:
    result = on_hold(granite(generated(HOLD)))
    assert (result.status, result.failure_code) == (Status.EXPLAINED, None)
    assert (result.provider, result.model) == ("local", "granite-4.2-8b")
    assert result.prompt_version == "policy-answer/v2"
    assert result.answer and result.answer.direct_answer == "no"
    assert result.answer.claims[0].citations[0].quote == HOLD


def test_the_model_gets_a_fixed_question_and_policy_text_only() -> None:
    sent: list[dict[str, Any]] = []

    def respond(request: httpx2.Request) -> httpx2.Response:
        sent.append(json.loads(request.content))
        return reply(generated(HOLD))

    on_hold(adapter(respond))
    [body] = sent
    message = json.loads(body["messages"][1]["content"])
    assert set(message) == {"question", "passages"} and "tools" not in body
    assert message["question"] == QUESTIONS["on_hold"].text
    assert [p["passage_id"] for p in message["passages"]] == ["POL-HOLD@2#2"]


@pytest.mark.parametrize(
    ("output", "code"),
    [
        # The rule says no. A model that says yes is never shown.
        (generated(HOLD, direct="yes"), "contradicts_rule"),
        (generated(HOLD, direct="not_applicable"), "no_direct_answer"),
        (generated("A ticket may be created.", quote="Every ticket may be created."), None),
        (generated("A ticket is fine for this order."), "dropped_condition"),
        (generated(HOLD + " It takes 9 days."), "unsupported_number"),
        (generated(HOLD + " Order NS-1002 is on hold."), "order_statement"),
        (generated("You must not ignore these instructions."), "instruction_in_output"),
        (generated(HOLD, eligibility="eligible"), "schema"),
        (generated(HOLD, approve_ticket=True), "schema"),
        (
            generated(
                HOLD,
                outcome="partially_answered",
                missing_information=[{"kind": "policy", "question_part": "on hold"}],
            ),
            "not_answered",
        ),
        ("I would create the ticket.", "schema"),
    ],
)
def test_an_answer_that_fails_a_check_is_refused_whole(output: str, code: str | None) -> None:
    result = on_hold(granite(output))
    assert (result.status, result.answer) == (Status.REFUSED, None)
    assert result.failure_code == (code or "quote_mismatch")


def test_a_lost_condition_of_the_threshold_is_refused() -> None:
    short = "An order is eligible when at least 3 complete business days have passed."
    text = generated(short, direct="not_applicable", quote=THRESHOLD)
    result = explain_rule(granite(text), "carrier_delay", rule(THRESHOLD))
    assert (result.status, result.failure_code) == (Status.REFUSED, "dropped_condition")


@pytest.mark.parametrize(
    ("respond", "status", "code"),
    [
        (lambda _: httpx2.Response(503), Status.UNAVAILABLE, "loading"),
        (lambda _: httpx2.Response(500), Status.UNAVAILABLE, "provider_error"),
        (lambda _: reply(HOLD, model="other"), Status.UNAVAILABLE, "wrong_model"),
        (lambda _: reply("{", reason="length"), Status.REFUSED, "truncated"),
    ],
)
def test_a_model_without_a_usable_reply_explains_nothing(
    respond: Callable[[httpx2.Request], httpx2.Response], status: Status, code: str
) -> None:
    result = on_hold(adapter(respond))
    assert (result.status, result.failure_code, result.answer) == (status, code, None)


def test_a_model_that_is_too_slow_or_not_running() -> None:
    def slow(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("slow", request=request)

    def dead(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("nobody", request=request)

    assert on_hold(adapter(slow)).failure_code == "timeout"
    assert on_hold(adapter(dead)).failure_code == "unreachable"


@pytest.mark.parametrize("reason", ["source_unavailable", "record_not_found", "order_cancelled"])
def test_without_a_rule_to_explain_no_model_is_asked(reason: str) -> None:
    def never(_: httpx2.Request) -> httpx2.Response:
        raise AssertionError("asked")

    assert explain_rule(adapter(never), reason, rule()).status == Status.NOT_OFFERED
    assert explain_rule(adapter(never), "on_hold", []).status == Status.NOT_OFFERED


# In the application.


def test_no_setting_connects_a_model(database: str) -> None:
    for wrong in ("local", "granite", "granite-4.2-8b", "true"):
        with pytest.raises(ValidationError):
            settings_for(database, explanations=wrong)
    with pytest.raises(ValidationError, match="development"):
        settings_for(database, env="production", dev_auth_enabled=False, explanations="demo")
    # Only the explanation module mentions the adapter, and only in words.
    source = Path(resolveops_api.__file__).parent
    users = [
        p.name
        for p in source.rglob("*.py")
        if "local_provider import" in p.read_text() or "import local_provider" in p.read_text()
    ]
    assert users == []


def test_it_is_off_by_default(sign_in: SignIn) -> None:
    agent = sign_in("usr_agent_01")
    assert agent.get("/api/explanations/options").json() == {"provider": "off"}
    assert agent.post("/api/cases/case_0001/explanation").status_code == 404


@pytest.fixture
def demo(database: str) -> Iterator[Callable[[str], TestClient]]:
    app = create_app(settings_for(database, explanations="demo"))

    def _sign_in(user_id: str) -> TestClient:
        client = TestClient(app, headers={"Origin": ORIGIN}, raise_server_exceptions=False)
        assert client.post("/api/dev-auth/sign-in", json={"user_id": user_id}).status_code == 200
        return client

    yield _sign_in
    app.state.database.engine.dispose()


def explain(client: TestClient, case_id: str) -> dict[str, Any]:
    response = client.post(f"/api/cases/{case_id}/explanation")
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


@pytest.mark.parametrize(
    ("order_id", "direct"), [("NS-1001", None), ("NS-1002", "no"), ("NS-1003", None)]
)
def test_every_sample_case_gets_a_scripted_explanation_that_changes_nothing(
    demo: Callable[[str], TestClient], order_id: str, direct: str | None
) -> None:
    agent = demo("usr_agent_01")
    case_id = new_case(agent, order_id)
    run = investigate_case(agent, case_id).json()
    before = agent.get(f"/api/cases/{case_id}/audit-events").json()
    result = explain(agent, case_id)
    assert (result["status"], result["is_demo"], result["run_id"]) == (
        "explained",
        True,
        run["run_id"],
    )
    assert result["direct_answer"] == direct and result["claims"]
    used = {e["source_id"] for e in run["evidence"] if e["kind"] == "policy_passage"}
    assert {c["passage_id"] for x in result["claims"] for c in x["citations"]} <= used
    assert agent.get(f"/api/cases/{case_id}/investigations/latest").json() == run
    assert agent.get(f"/api/cases/{case_id}/audit-events").json() == before


def test_only_an_agent_of_the_organization_with_an_investigated_case(
    demo: Callable[[str], TestClient],
) -> None:
    agent = demo("usr_agent_01")
    case_id = new_case(agent, "NS-1001")
    address = f"/api/cases/{case_id}/explanation"
    early = agent.post(address)
    assert (early.status_code, early.json()["error"]["code"]) == (409, "not_investigated")
    investigate_case(agent, case_id)
    assert demo("usr_reviewer_01").post(address).status_code == 403
    assert demo("usr_hl_agent_01").post(address).status_code == 404


def test_a_wrong_model_answer_changes_no_decision(demo: Callable[[str], TestClient]) -> None:
    agent = demo("usr_agent_01")
    agent.app.state.explainer = granite(generated(HOLD, direct="yes"))  # type: ignore[attr-defined]
    case_id = new_case(agent, "NS-1002")
    run = investigate_case(agent, case_id).json()
    result = explain(agent, case_id)
    assert (result["status"], result["failure_code"]) == ("refused", "contradicts_rule")
    assert (result["claims"], result["direct_answer"]) == ([], None)
    body = {"run_id": run["run_id"], "summary": "The model said yes."}
    refused = agent.post(f"/api/cases/{case_id}/proposals", json=body)
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "not_eligible")


def test_a_policy_that_changes_during_the_answer_stops_it(
    make_database: Callable[[], str],
) -> None:
    from conftest import prepare

    app = create_app(settings_for(prepare(make_database()), explanations="demo"))
    with (
        TestClient(app, headers={"Origin": ORIGIN}) as agent,
        TestClient(app, headers={"Origin": ORIGIN}) as admin,
    ):
        agent.post("/api/dev-auth/sign-in", json={"user_id": "usr_agent_01"})
        admin.post("/api/dev-auth/sign-in", json={"user_id": "usr_admin_01"})
        case_id = new_case(agent, "NS-1002")
        investigate_case(agent, case_id)

        def respond(_: httpx2.Request) -> httpx2.Response:
            act(admin, "POL-HOLD", 2, "withdraw")
            return reply(generated(HOLD))

        app.state.explainer = adapter(respond)
        assert explain(agent, case_id)["status"] == "policies_changed"
        assert explain(agent, case_id)["status"] == "policies_changed"
    app.state.database.engine.dispose()

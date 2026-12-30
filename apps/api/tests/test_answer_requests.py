"""One key reaches the model at most once. The provider is fake and counts its calls."""

import os
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from conftest import API_ROOT, ORIGIN, app_url
from resolveops_api.answer_requests import ReservedGenerator, reserve
from resolveops_api.auth import Identity
from resolveops_api.demo_provider import DemoGenerator
from resolveops_api.errors import ApiError
from resolveops_api.generation import GenerationUnavailable, Prompt, build_prompt
from resolveops_api.main import create_app
from resolveops_api.permissions import Role
from resolveops_api.retrieval import KeywordRetriever, SearchMethod
from resolveops_api.routes import answers
from resolveops_api.search_index import SearchUnavailable
from test_answers import Scripted, abstains, output, use
from test_index import Setup, embedder, setup  # noqa: F401 - fixtures

QUESTION = "When can I open a delay investigation?"
KEY = "11111111-aaaa-bbbb"


def send(client: TestClient, key: str | None = KEY, question: str = QUESTION, **extra: Any) -> Any:
    # Keyword search needs no index, so a new process can use it at once.
    body = {"question": question, "method": "full-text"} | extra
    return client.post(
        "/api/answers", json=body, headers={"Idempotency-Key": key} if key is not None else {}
    )


def result(response: Any) -> tuple[int, str]:
    body = response.json()
    return response.status_code, body["error"]["code"] if "error" in body else body["outcome"]


def restarted(setup: Setup, generator: Scripted) -> FastAPI:  # noqa: F811
    """A second copy of the API with the same database and nothing else in common."""
    app = create_app(setup.app.state.settings)
    app.state.generator = generator
    return app


def signed_in(app: FastAPI, user_id: str = "usr_agent_01") -> TestClient:
    client = TestClient(app, headers={"Origin": ORIGIN}, raise_server_exceptions=False)
    assert client.post("/api/dev-auth/sign-in", json={"user_id": user_id}).is_success
    return client


def time_passes(setup: Setup) -> None:  # noqa: F811
    setup.execute("UPDATE answer_requests SET busy_until = now() - interval '1 second'")


def states(setup: Setup) -> list[tuple[Any, ...]]:  # noqa: F811
    return setup.execute("SELECT state, attempt FROM answer_requests ORDER BY created_at")


def test_simultaneous_requests_ask_the_model_once(setup: Setup) -> None:  # noqa: F811
    working, finish = threading.Event(), threading.Event()

    def slowly(prompt: Prompt) -> str:
        working.set()
        assert finish.wait(20)
        return abstains(prompt)

    generator = use(setup, slowly)
    # Two copies of the API, because a lock inside one process would not be enough.
    apps = [setup.app, restarted(setup, generator)]
    clients = [signed_in(apps[i % 2]) for i in range(10)]
    start = threading.Barrier(10)

    def at_once(client: TestClient) -> Any:
        start.wait()
        return send(client)

    with ThreadPoolExecutor(10) as pool:
        replies = [pool.submit(at_once, client) for client in clients]
        assert working.wait(20)
        # Everyone else gets a reply while the model is still working.
        while sum(reply.done() for reply in replies) < 9:
            threading.Event().wait(0.01)
        finish.set()
        found = sorted(result(reply.result()) for reply in replies)
    assert found == [(201, "insufficient_evidence")] + [(409, "in_progress")] * 9
    assert len(generator.prompts) == 1

    [first, second] = [send(client).json() for client in clients[:2]]
    assert first == second and first["outcome"] == "insufficient_evidence"
    assert len(generator.prompts) == 1
    assert setup.execute("SELECT count(*) FROM policy_answers") == [(1,)]
    events = "SELECT count(*) FROM audit_events WHERE event_type = 'answer.recorded'"
    assert setup.execute(events) == [(1,)]


def test_a_key_belongs_to_one_user_and_one_payload(setup: Setup) -> None:  # noqa: F811
    generator = use(setup, abstains)
    agent = setup.sign_in("usr_agent_01")
    first = send(agent).json()
    for changed in ({"question": "When may I open it?"}, {"method": "bm25"}):
        assert result(send(agent, **changed)) == (409, "key_reused")
    assert len(generator.prompts) == 1

    others = [send(setup.sign_in(user)).json() for user in ("usr_reviewer_01", "usr_hl_agent_01")]
    ids = {answer["answer_id"] for answer in (first, *others)}
    assert len(ids) == len(generator.prompts) == 3
    # Neither the key nor the question can be read from the reservations.
    stored = str(setup.execute("SELECT * FROM answer_requests"))
    assert KEY not in stored and "delay" not in stored


def test_no_provider_can_be_reached_without_a_key(setup: Setup) -> None:  # noqa: F811
    generator = use(setup, abstains)
    agent = setup.sign_in("usr_agent_01")
    assert result(send(agent, None)) == (400, "key_required")
    for bad in ("", "short", "x" * 65, "has spaces in the key"):
        assert result(send(agent, bad)) == (422, "invalid_request")
    assert generator.prompts == [] and states(setup) == []

    # The demo costs nothing, but it follows the same rule as every other provider.
    setup.app.state.generator = DemoGenerator()
    assert result(send(agent, None)) == (400, "key_required")
    # Without a provider there is nothing to protect.
    setup.app.state.generator = None
    assert result(send(agent, None)) == (201, "generation_unavailable")


def test_a_different_payload_is_refused_while_the_first_is_running(
    setup: Setup,  # noqa: F811
) -> None:
    agent = setup.sign_in("usr_agent_01")
    during: list[Any] = []

    def model(prompt: Prompt) -> str:
        during.append(result(send(agent, question="Something else?")))
        during.append(result(send(agent)))
        return abstains(prompt)

    generator = use(setup, model)
    assert send(agent).status_code == 201
    assert during == [(409, "key_reused"), (409, "in_progress")]
    assert len(generator.prompts) == 1


def test_a_failure_of_the_model_is_the_result(setup: Setup) -> None:  # noqa: F811
    def timeout(_: Prompt) -> str:
        raise GenerationUnavailable("timeout")

    agent = setup.sign_in("usr_agent_01")
    for key, act, outcome in (
        ("timeout-timeout-1", timeout, "generation_unavailable"),
        ("invalid-invalid-1", lambda _: "not json", "invalid_generation"),
    ):
        generator = use(setup, act)
        first, again = send(agent, key), send(agent, key)
        assert first.json() == again.json() and first.json()["outcome"] == outcome
        assert len(generator.prompts) == 1


def test_an_unknown_outcome_is_reported_and_never_sent_again(
    setup: Setup,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = setup.sign_in("usr_agent_01")

    def crash(_: Prompt) -> str:
        raise RuntimeError("a fault in the adapter")

    generator = use(setup, crash)
    assert send(agent).status_code == 500
    for _ in range(3):
        assert result(send(agent)) == (409, "outcome_unknown")
    assert len(generator.prompts) == 1

    # The model answers, but the answer cannot be saved.
    generator = use(setup, abstains)
    with monkeypatch.context() as patch:

        def broken(*_: Any) -> None:
            raise OperationalError("lost", None, Exception())

        patch.setattr(answers, "save", broken)
        assert send(agent, "save-save-save-save").status_code >= 500
    assert result(send(agent, "save-save-save-save")) == (409, "outcome_unknown")
    assert len(generator.prompts) == 1
    assert setup.execute("SELECT count(*) FROM policy_answers") == [(0,)]
    # A new key is a new question, which is the user's own decision.
    assert send(agent, "a-new-decision-01").status_code == 201


def test_a_failed_search_sends_nothing_so_the_same_key_can_continue(
    setup: Setup,  # noqa: F811
) -> None:
    agent = setup.sign_in("usr_agent_01")
    generator = use(setup, abstains)
    working = setup.app.state.retrievers[SearchMethod.FULL_TEXT]

    class Broken(KeywordRetriever):
        def search(self, *_: Any) -> Any:
            raise SearchUnavailable

    setup.app.state.retrievers[SearchMethod.FULL_TEXT] = Broken()
    assert send(agent).status_code == 503
    setup.app.state.retrievers[SearchMethod.FULL_TEXT] = working
    assert send(agent).status_code == 201
    assert len(generator.prompts) == 1 and states(setup) == [("finished", 2)]


def test_lost_access_ends_the_reservation(setup: Setup) -> None:  # noqa: F811
    reviewer = setup.sign_in("usr_reviewer_01")
    role = "UPDATE memberships SET role = '{}' WHERE user_id = 'usr_reviewer_01'"

    def demote(prompt: Prompt) -> Any:
        setup.execute(role.format("support_agent"))
        return output("insufficient_evidence", missing=[prompt.question])

    generator = use(setup, demote)
    for _ in range(2):
        assert result(send(reviewer)) == (409, "access_changed")
    assert len(generator.prompts) == 1 and states(setup) == [("discarded", 1)]


# A real process that dies without any chance to clean up.
CRASH = """
import os, sys
from pathlib import Path
from fastapi.testclient import TestClient
from resolveops_api.main import create_app
from resolveops_api.retrieval import SearchMethod

place, calls = sys.argv[1], Path(sys.argv[2])

class Model:
    provider = "fake"
    model = "fake"
    def generate(self, prompt):
        with calls.open("a") as file:
            file.write("called\\n")
        os._exit(9)

class Search:
    name = "fake"
    def search(self, *_):
        os._exit(9)

app = create_app()
app.state.generator = Model()
if place == "before":
    app.state.retrievers[SearchMethod.FULL_TEXT] = Search()
client = TestClient(app, headers={"Origin": "http://localhost:3000"})
client.post("/api/dev-auth/sign-in", json={"user_id": "usr_agent_01"}).raise_for_status()
client.post("/api/answers", json={"question": sys.argv[3], "method": "full-text"},
            headers={"Idempotency-Key": sys.argv[4]})
"""


def killed(setup: Setup, place: str, calls: Path) -> None:  # noqa: F811
    name = setup.owner_dsn.rsplit("/", 1)[1]
    environment = {
        "PATH": os.environ["PATH"],
        "RESOLVEOPS_ENV": "development",
        "RESOLVEOPS_DEV_AUTH_ENABLED": "true",
        "RESOLVEOPS_DATABASE_URL": app_url(name),
    }
    command = [sys.executable, "-c", CRASH, place, str(calls), QUESTION, KEY]
    process = subprocess.run(  # noqa: S603 - our own script
        command, cwd=API_ROOT, env=environment, capture_output=True, text=True, timeout=60
    )
    assert process.returncode == 9, process.stderr


def test_a_restart_never_sends_an_uncertain_request_again(
    setup: Setup,  # noqa: F811
    tmp_path: Path,
) -> None:
    calls = tmp_path / "calls"
    killed(setup, "during", calls)
    assert calls.read_text() == "called\n" and states(setup) == [("sent", 1)]

    generator = Scripted(abstains)
    client = signed_in(restarted(setup, generator))
    assert result(send(client)) == (409, "in_progress"), "it could still be running"
    time_passes(setup)
    for _ in range(2):
        assert result(send(client)) == (409, "outcome_unknown")
    assert generator.prompts == [] and states(setup) == [("sent", 1)]


def test_a_restart_continues_a_request_that_was_never_sent(
    setup: Setup,  # noqa: F811
    tmp_path: Path,
) -> None:
    calls = tmp_path / "calls"
    killed(setup, "before", calls)
    assert not calls.exists() and states(setup) == [("reserved", 1)]

    generator = Scripted(abstains)
    client = signed_in(restarted(setup, generator))
    assert result(send(client)) == (409, "in_progress")
    time_passes(setup)
    assert send(client).status_code == 201
    assert len(generator.prompts) == 1 and states(setup) == [("finished", 2)]


def test_a_slow_worker_cannot_send_after_another_took_over(setup: Setup) -> None:  # noqa: F811
    identity = Identity(
        "usr_agent_01", "", "org_northstar", "", "UTC", Role.SUPPORT_AGENT, "req_test"
    )
    database = setup.app.state.database
    slow = reserve(database, identity, KEY, ["q", None])
    time_passes(setup)
    fast = reserve(database, identity, KEY, ["q", None])
    generator = Scripted(abstains)
    prompt = build_prompt("q", [])
    with pytest.raises(ApiError, match="still being answered"):
        ReservedGenerator(generator, slow).generate(prompt)
    slow.release()  # This must not end the reservation of the new worker.
    ReservedGenerator(generator, fast).generate(prompt)
    with pytest.raises(ApiError, match="still being answered"):
        reserve(database, identity, KEY, ["q", None])
    with pytest.raises(ApiError, match="still being answered"):
        ReservedGenerator(generator, fast).generate(prompt)
    assert len(generator.prompts) == 1

    # A slow worker that did send may still save its answer.
    time_passes(setup)
    with pytest.raises(ApiError, match="was lost"):
        reserve(database, identity, KEY, ["q", None])
    with database.transaction(org_id="org_northstar", user_id="usr_agent_01") as db:
        fast.finish(db)
    assert reserve(database, identity, KEY, ["q", None]).finished


def test_the_database_protects_the_reservations(setup: Setup) -> None:  # noqa: F811
    use(setup, abstains)
    assert send(setup.sign_in("usr_agent_01")).status_code == 201
    # The answer expires. The reservation stays, so an old key still sends nothing.
    setup.execute("UPDATE policy_answers SET expires_at = now()")
    generator = use(setup, abstains)
    assert send(setup.sign_in("usr_agent_01")).status_code == 404
    assert generator.prompts == []

    dsn = app_url(setup.owner_dsn.rsplit("/", 1)[1]).replace("+psycopg", "")
    become = (
        "SELECT set_config('app.org_id', 'org_northstar', false),"
        " set_config('app.user_id', %s, false)"
    )
    with psycopg.connect(dsn, autocommit=True) as db:
        db.execute(become, ["usr_reviewer_01"])
        assert db.execute("SELECT count(*) FROM answer_requests").fetchone() == (0,)
        db.execute(become, ["usr_agent_01"])
        for statement, refused in (
            ("DELETE FROM answer_requests", "permission denied"),
            ("UPDATE answer_requests SET payload_hash = 'x'", "permission denied"),
            ("UPDATE answer_requests SET state = 'reserved'", "cannot go back"),
        ):
            with pytest.raises(psycopg.Error, match=refused):
                db.execute(statement)

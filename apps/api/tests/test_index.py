"""BM25, semantic and hybrid search, with a real Qdrant server and the real model."""

import json
import os
import shutil
import subprocess
import sys
import warnings
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from qdrant_client import models as q

import compare
import run as evaluation
from conftest import ORIGIN, app_url, owner_url, prepare, settings_for
from resolveops_api import embedding, search_index
from resolveops_api.db import Database
from resolveops_api.embedding import Embedder, ModelUnavailable
from resolveops_api.indexing import Indexer
from resolveops_api.main import create_app
from resolveops_api.permissions import READABLE_AUDIENCES, Role
from resolveops_api.retrieval import (
    IndexNotReady,
    IndexRetriever,
    KeywordRetriever,
    RetrievalScope,
    SearchMethod,
    fuse,
)
from resolveops_api.search_index import IndexMismatch, SearchIndex, SearchUnavailable, VersionKey
from test_documents import act, new_id, upload

MODEL = Path(os.environ.get("RESOLVEOPS_MODEL_DIR", Path(__file__).parents[1] / ".models"))
INDEXED = [SearchMethod.BM25, SearchMethod.SEMANTIC, SearchMethod.HYBRID]
NOW = datetime(2026, 3, 16, tzinfo=UTC)
AGENT = RetrievalScope("org_northstar", Role.SUPPORT_AGENT, NOW)
NOTHING_DONE = {"written": 0, "dates_changed": 0, "removed": 0}


@pytest.fixture(scope="session")
def embedder() -> Embedder:
    return Embedder(MODEL)


class Setup:
    """A new database with the seed corpus, and its own Qdrant collection."""

    def __init__(self, name: str, embedder: Embedder) -> None:
        self.owner_dsn = owner_url(name).replace("+psycopg", "")
        self.index = compare.test_index()
        self.database = Database(app_url(name))
        self.indexer = Indexer(self.database, self.index, embedder)
        self.app = create_app(settings_for(name))
        self.app.state.retrievers |= {m: IndexRetriever(m, self.index, embedder) for m in INDEXED}

    def sign_in(self, user_id: str) -> TestClient:
        client = TestClient(self.app, headers={"Origin": ORIGIN}, raise_server_exceptions=False)
        assert client.post("/api/dev-auth/sign-in", json={"user_id": user_id}).is_success
        return client

    def execute(self, statement: str) -> list[tuple[Any, ...]]:
        with psycopg.connect(self.owner_dsn, autocommit=True) as owner:
            cursor = owner.execute(statement)
            return cursor.fetchall() if cursor.description else []

    def search(self, method: SearchMethod, query: str, scope: RetrievalScope = AGENT) -> list[str]:
        with self.database.transaction(org_id=scope.org_id, role=scope.role) as db:
            retriever = self.app.state.retrievers[method]
            return [p.passage_id for p in retriever.search(db, scope, query, 20).passages]


@pytest.fixture
def setup(make_database: Callable[[], str], embedder: Embedder) -> Iterator[Setup]:
    created = Setup(prepare(make_database()), embedder)
    created.indexer.run()
    yield created
    created.index.drop()
    created.database.engine.dispose()
    created.app.state.database.engine.dispose()


def get(client: TestClient, query: str, method: str, **params: object) -> Any:
    return client.get("/api/search", params={"q": query, "method": method, **params})


def ids(response: Any) -> list[str]:
    assert response.status_code == 200, response.text
    return [item["passage_id"] for item in response.json()["items"]]


def test_quality_matches_the_recorded_comparison(setup: Setup, embedder: Embedder) -> None:
    """A change in ranking must be deliberate: review it, then run compare.py --write."""
    recorded = json.loads(compare.COMPARISON.read_text())
    retrievers = compare.build_retrievers(setup.index, embedder)
    measured = compare.quality(setup.database, setup.owner_dsn, retrievers)
    assert measured == recorded["datasets"]
    assert recorded["index_config"] == search_index.INDEX_CONFIG
    checks = [m["access"] for methods in measured.values() for m in methods.values()]
    assert all(c["violations"] == 0 for c in checks) and sum(c["passages_checked"] for c in checks)
    # The full-text results are still those of G2.
    g2 = json.loads(evaluation.BASELINE.read_text())
    now = measured["retrieval-dev-v1"]["full-text"]
    assert now["queries"] == g2["configurations"]["selected"]["queries"]


def test_index_filter_alone_respects_access_and_dates(setup: Setup, embedder: Embedder) -> None:
    """Qdrant's own answers, before PostgreSQL checks them."""
    vector, checked = embedder.query("order"), 0
    old = datetime(2026, 2, 28, 15, 59, 59, tzinfo=UTC)
    for org_id in ("org_northstar", "org_harborlight"):
        for role in Role:
            for as_of in (NOW, old, datetime(2025, 6, 30, tzinfo=UTC)):
                scope = RetrievalScope(org_id, role, as_of)
                lists = setup.index.search(scope, 50, words="order carrier ticket", vector=vector)
                audiences = "', '".join(READABLE_AUDIENCES[role])
                rows = setup.execute(f"""
                    SELECT passage_id FROM policy_passages
                    JOIN policy_versions v USING (org_id, policy_id, version)
                    JOIN policy_documents USING (org_id, policy_id)
                    WHERE org_id = '{org_id}' AND audience IN ('{audiences}')
                      AND effective_from <= '{as_of.isoformat()}'
                      AND (effective_to IS NULL OR effective_to > '{as_of.isoformat()}')
                """)
                allowed = {row[0] for row in rows}
                # The vector search is not limited by words, so it returns all of them.
                assert {c.passage_id for c in lists[1]} == allowed
                assert {c.passage_id for c in lists[0]} <= allowed
                checked += len(allowed)
    assert checked > 50


def test_scores_do_not_depend_on_hidden_documents(setup: Setup) -> None:
    def scores() -> list[tuple[str, float]]:
        found = setup.index.search(AGENT, 50, words="carrier order delay", vector=None)[0]
        return [(c.passage_id, c.score) for c in found]

    before = scores()
    text = b"## Carrier\n" + b"The carrier order delay carrier. " * 30
    for user, audience in (("usr_hl_admin_01", "all_staff"), ("usr_admin_01", "admins")):
        admin, policy_id = setup.sign_in(user), new_id()
        assert upload(admin, policy_id, text, audience=audience).status_code == 201
        assert act(admin, policy_id, 1, "publish").status_code == 200
    assert setup.indexer.run()["written"] == 2
    assert len(before) > 3 and scores() == before


@pytest.mark.parametrize("method", INDEXED)
def test_publishing_and_withdrawing(setup: Setup, method: SearchMethod) -> None:
    admin, agent, policy_id = setup.sign_in("usr_admin_01"), setup.sign_in("usr_agent_01"), new_id()
    query, passage = "zebra crossing", f"{policy_id}@1#1"

    upload(admin, policy_id, b"## Zebra\nA zebra crossing <b>rule</b>.")
    assert setup.indexer.run() == NOTHING_DONE  # Drafts are not indexed.
    assert passage not in ids(get(agent, query, method))

    act(admin, policy_id, 1, "publish")
    waiting = get(agent, query, method)
    assert waiting.status_code == 503
    assert waiting.json()["error"]["code"] == "search_index_updating"
    assert get(agent, query, "full-text").status_code == 200
    setup.indexer.run()
    assert ids(get(agent, query, method))[0] == passage

    # A version that starts later leaves today's answer alone, and ends the old one on time.
    upload(admin, policy_id, b"## Zebra\nA new zebra crossing rule.", first_day="2090-01-01")
    act(admin, policy_id, 2, "publish")
    assert ids(get(agent, query, method))[0] == passage
    assert get(agent, query, method, as_of_date="2090-01-01").status_code == 503
    assert setup.indexer.run() == {"written": 1, "dates_changed": 1, "removed": 0}
    assert passage not in ids(get(agent, query, method, as_of_date="2090-01-01"))
    # The index itself has the new end date. PostgreSQL's check is not what hides it.
    later = replace(AGENT, as_of=datetime(2090, 6, 1, tzinfo=UTC))
    proposed = setup.index.search(later, 50, words=query, vector=None)[0]
    assert [c.passage_id for c in proposed] == [f"{policy_id}@2#1"]
    assert passage in ids(get(agent, query, method, as_of_date="2089-12-31"))

    act(admin, policy_id, 1, "withdraw")
    assert get(agent, query, method).status_code == 503
    setup.indexer.run()
    assert passage not in ids(get(agent, query, method))
    assert setup.indexer.run() == NOTHING_DONE


def test_hidden_documents_do_not_make_search_wait(setup: Setup) -> None:
    """Otherwise an agent could notice that something restricted has changed."""
    admin, policy_id = setup.sign_in("usr_admin_01"), new_id()
    upload(admin, policy_id, audience="reviewers")
    act(admin, policy_id, 1, "publish")
    assert get(setup.sign_in("usr_reviewer_01"), "carrier", "hybrid").status_code == 503
    assert get(setup.sign_in("usr_agent_01"), "carrier", "hybrid").status_code == 200
    assert get(setup.sign_in("usr_hl_agent_01"), "carrier", "hybrid").status_code == 200
    # The same without row-level security, which the schema owner bypasses.
    setup.database = Database(setup.owner_dsn.replace("postgresql:", "postgresql+psycopg:"))
    assert setup.search(SearchMethod.HYBRID, "carrier")
    with pytest.raises(IndexNotReady):
        setup.search(SearchMethod.HYBRID, "carrier", replace(AGENT, role=Role.REVIEWER))


@pytest.mark.parametrize("method", INDEXED)
def test_a_wrong_index_cannot_expose_a_passage(setup: Setup, method: SearchMethod) -> None:
    """The record says that all is well, but Qdrant holds stale or altered entries."""
    # Withdrawn, with no trace in the record.
    setup.execute("DELETE FROM policy_index_versions WHERE policy_id = 'POL-HOLD'")
    setup.execute(
        "UPDATE policy_versions SET status = 'withdrawn', withdrawn_at = now()"
        " WHERE policy_id = 'POL-HOLD'"
    )
    # Altered: a restricted document, an old version and another organization's document.
    client, name = setup.index.client, setup.index.name

    def alter(org_id: str, policy_id: str, version: int, changes: dict[str, Any]) -> None:
        key = VersionKey(org_id, policy_id, version)
        client.set_payload(name, changes, points=search_index.version_filter(key), wait=True)

    alter("org_northstar", "POL-REVIEW", 1, {"audience": "all_staff"})
    alter("org_northstar", "POL-DELAY", 1, {"effective_to": search_index.OPEN_END})
    alter("org_harborlight", "POL-DELAY", 1, {"org_id": "org_northstar", "policy_id": "X"})

    query = "ticket reject payment hold carrier business days pallet number"
    proposed = setup.index.search(AGENT, 50, words=query, vector=None)[0]
    wrong = ("POL-HOLD", "POL-REVIEW", "POL-DELAY@1")
    assert all(any(c.passage_id.startswith(w) for c in proposed) for w in wrong)
    found = setup.search(method, query)
    assert found and not [i for i in found if i.startswith(wrong)]


def test_same_passage_id_in_two_organizations(setup: Setup) -> None:
    client = setup.sign_in("usr_hl_agent_01")
    for method in INDEXED:
        items = get(client, "how long to wait for furniture", method).json()["items"]
        assert items[0]["passage_id"] == "POL-DELAY@1#1"
        assert items[0]["title"] == "Late Delivery Policy"
        assert "furniture" in "".join(part["text"] for part in items[0]["snippet"])
        assert {i["policy_id"] for i in items} == {"POL-DELAY"}


def test_interrupted_indexing_recovers_without_duplicates(
    setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    total = setup.index.count()
    admin, policy_id = setup.sign_in("usr_admin_01"), new_id()
    upload(admin, policy_id, b"".join(b"## S%d\nRule %d.\n" % (i, i) for i in range(5)))
    act(admin, policy_id, 1, "publish")
    write = setup.index.write

    def write_some(key: Any, audience: Any, starts: Any, ends: Any, passages: Any) -> None:
        write(key, audience, starts, ends, passages[:2])
        raise SearchUnavailable("stopped")

    monkeypatch.setattr(setup.index, "write", write_some)
    with pytest.raises(SearchUnavailable):
        setup.indexer.run()
    assert setup.index.count() == total + 2
    with pytest.raises(IndexNotReady):
        setup.search(SearchMethod.HYBRID, "rule")
    monkeypatch.undo()
    assert setup.indexer.run()["written"] == 1
    assert setup.index.count() == total + 5
    assert setup.indexer.run() == NOTHING_DONE
    # Withdrawn after an interrupted write: the partial passages go too.
    setup.execute("UPDATE policy_index_versions SET status = 'writing'")
    act(admin, policy_id, 1, "withdraw")
    setup.indexer.run()
    assert setup.index.count() == total


def test_indexing_repairs_a_damaged_index(setup: Setup) -> None:
    total, everything = setup.index.count(), setup.search(SearchMethod.SEMANTIC, "order")
    key = VersionKey("org_northstar", "POL-HOLD", 1)
    # Missing passages.
    setup.index.remove(key)
    assert setup.indexer.run()["written"] == 1
    # Passages that no record mentions.
    setup.execute("DELETE FROM policy_index_versions WHERE policy_id = 'POL-HOLD'")
    setup.indexer.run()
    assert setup.index.count() == total
    # The same, for a policy that is no longer published.
    setup.execute("DELETE FROM policy_index_versions WHERE policy_id = 'POL-HOURS'")
    setup.execute(
        "UPDATE policy_versions SET status = 'withdrawn', withdrawn_at = now()"
        " WHERE policy_id = 'POL-HOURS'"
    )
    setup.indexer.run()
    assert setup.index.count(VersionKey("org_northstar", "POL-HOURS", 1)) == 0
    total, everything = setup.index.count(), setup.search(SearchMethod.SEMANTIC, "order")
    # The whole collection is gone, for example with its volume.
    setup.index.drop()
    with pytest.raises(SearchUnavailable):
        setup.search(SearchMethod.SEMANTIC, "order")
    assert setup.indexer.run()["written"] == 8
    assert setup.indexer.run(rebuild=True)["written"] == 8
    assert setup.index.count() == total
    assert setup.search(SearchMethod.SEMANTIC, "order") == everything


def test_configurations_are_never_mixed(setup: Setup, embedder: Embedder) -> None:
    url = f"http://127.0.0.1:{os.environ.get('TEST_QDRANT_PORT', '56333')}"
    prefix = setup.index.name.rpartition("-")[0]
    changed = search_index.INDEX_CONFIG | {"embedding": {"model": "another"}}
    other = SearchIndex(url, "local-index-writer", prefix=prefix, config=changed)
    assert other.name != setup.index.name
    # An API with another model finds no index of its own, and does not use this one.
    setup.app.state.retrievers[SearchMethod.HYBRID] = IndexRetriever(
        SearchMethod.HYBRID, other, embedder
    )
    with pytest.raises(IndexNotReady):
        setup.search(SearchMethod.HYBRID, "order")
    # A collection with the right name and the wrong contents is refused.
    setup.index.client.create_collection(
        other.name, vectors_config={"dense": q.VectorParams(size=8, distance=q.Distance.COSINE)}
    )
    try:
        with pytest.raises(IndexMismatch):
            Indexer(setup.database, other, embedder).run()
    finally:
        other.drop()


def test_index_state_is_limited_to_readable_versions(setup: Setup) -> None:
    def visible(org_id: str, role: str) -> set[tuple[str, str]]:
        with psycopg.connect(
            str(
                setup.database.engine.url.set(drivername="postgresql").render_as_string(
                    hide_password=False
                )
            )
        ) as app:
            for name, value in (("app.org_id", org_id), ("app.role", role)):
                app.execute("SELECT set_config(%s, %s, true)", [name, value])
            rows = app.execute("SELECT DISTINCT org_id, policy_id FROM policy_index_versions")
            return {(row[0], row[1]) for row in rows}

    assert visible("org_harborlight", "admin") == {("org_harborlight", "POL-DELAY")}
    assert ("org_northstar", "POL-REVIEW") not in visible("org_northstar", "support_agent")
    assert ("org_northstar", "POL-REVIEW") in visible("org_northstar", "reviewer")


def test_without_qdrant_or_model_only_full_text_works(database: str, tmp_path: Path) -> None:
    def statuses(**changes: object) -> dict[str, int]:
        app = create_app(settings_for(database, **changes))
        with TestClient(app, headers={"Origin": ORIGIN}) as client:
            client.post("/api/dev-auth/sign-in", json={"user_id": "usr_agent_01"})
            assert client.get("/health/ready").status_code == 200
            answers = {m.value: get(client, "carrier", m.value) for m in SearchMethod}
            for answer in answers.values():
                if answer.status_code == 503:
                    assert "items" not in answer.json()
            return {name: answer.status_code for name, answer in answers.items()}

    down = {"full-text": 200, "bm25": 503, "semantic": 503, "hybrid": 503}
    assert statuses() == down
    assert statuses(qdrant_url="http://127.0.0.1:9", model_dir=MODEL) == down
    # A changed model file is refused.
    for file in MODEL.glob("*.*"):
        shutil.copy(file, tmp_path)
    with (tmp_path / "model.onnx").open("r+b") as model:
        model.write(b"changed")
    with pytest.raises(ModelUnavailable):
        Embedder(tmp_path)
    assert statuses(qdrant_url="http://127.0.0.1:9", model_dir=tmp_path) == down


def test_unavailable_qdrant_is_reported_and_not_replaced(setup: Setup, embedder: Embedder) -> None:
    gone = SearchIndex("http://127.0.0.1:9", "x", prefix=setup.index.name.rpartition("-")[0])
    assert gone.name == setup.index.name
    client = setup.sign_in("usr_agent_01")
    for method in INDEXED:
        setup.app.state.retrievers[method] = IndexRetriever(method, gone, embedder)
        answer = get(client, "carrier", method)
        assert answer.status_code == 503
        assert answer.json()["error"]["code"] == "search_unavailable"


def test_a_key_without_encryption_warns_unless_it_stays_on_this_computer() -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        for url in ("http://127.0.0.1:9", "http://localhost:9", "https://qdrant.example:9"):
            SearchIndex(url, "x")
        for url in ("http://qdrant:6333", "http://127.0.0.1.example:9"):
            with pytest.raises(UserWarning, match="insecure connection"):
                SearchIndex(url, "x")


def test_production_offers_only_the_supported_methods(database: str) -> None:
    app = create_app(settings_for(database))
    with TestClient(app, headers={"Origin": ORIGIN}) as client:
        client.post("/api/dev-auth/sign-in", json={"user_id": "usr_agent_01"})
        assert client.get("/api/search/methods").json() == {
            "default": "hybrid",
            "methods": ["full-text", "bm25", "semantic", "hybrid"],
        }
        app.state.settings = app.state.settings.model_copy(update={"env": "production"})
        assert client.get("/api/search/methods").json()["methods"] == ["hybrid", "full-text"]
        assert get(client, "carrier", "bm25").status_code == 422
        assert get(client, "carrier", "full-text").status_code == 200
        assert get(client, "carrier", "other").status_code == 422


def test_model_reads_long_passages_only_in_part(embedder: Embedder) -> None:
    vectors, truncated = embedder.passages(["short", "9 " * 600])
    assert truncated == 1 and [len(v) for v in vectors] == [embedding.DIMENSIONS] * 2
    assert all(abs(sum(x * x for x in v) - 1) < 1e-5 for v in vectors)
    # The same text gives the same vector alone and next to a longer one.
    alone = embedder.passages(["short"])[0][0]
    assert sum(a * b for a, b in zip(alone, vectors[0], strict=True)) > 0.9999


def test_the_model_runtime_sends_no_usage_events(tmp_path: Path) -> None:
    """In a new process, because the setting counts only before the runtime starts."""
    code = (
        "from pathlib import Path; from resolveops_api.embedding import Embedder;"
        f"Embedder(Path({str(MODEL)!r})).query('order')"
    )
    environment = {k: v for k, v in os.environ.items() if k != "ORT_DISABLE_TELEMETRY"}
    # The runtime would keep its device ID and unsent events below the home folder.
    environment |= {"HOME": str(tmp_path), "XDG_CACHE_HOME": str(tmp_path)}
    environment = {k: v for k, v in environment.items() if k not in ("CI", "GITHUB_ACTIONS")}
    subprocess.run([sys.executable, "-c", code], env=environment, check=True)  # noqa: S603
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []


def test_fusion_uses_positions_and_a_fixed_order() -> None:
    assert [i for i, _ in fuse([["a", "b", "c"], ["c", "d"]])] == ["c", "a", "b", "d"]
    assert fuse([["b"], ["a"]]) == [("a", 1 / 61), ("b", 1 / 61)]
    assert fuse([[], ["a"]]) == [("a", 1 / 61)]


def test_unusual_queries_are_treated_as_words(setup: Setup) -> None:
    unmatched = replace(AGENT, as_of=datetime(2025, 1, 1, tzinfo=UTC))
    for query in ("the and of", "🚚", "\\' OR 1=1; --", '{"must": []}', "x" * 300):
        for method in INDEXED:
            setup.search(method, query)
            assert setup.search(method, query, unmatched) == []
    assert KeywordRetriever().name.startswith("postgresql")

import json
from collections.abc import Callable, Iterator

import pytest

import run as evaluation
from conftest import SignIn, app_url, owner_url, prepare
from resolveops_api.db import Database
from resolveops_api.seed_data import SEED_POLICIES
from test_documents import act, new_id, upload


@pytest.fixture(scope="module")
def corpus(make_database: Callable[[], str]) -> Iterator[tuple[Database, str]]:
    """Only the corpus of the recorded baseline: no other documents and no later versions."""
    name = prepare(make_database(), SEED_POLICIES)
    database = Database(app_url(name))
    yield database, owner_url(name).replace("+psycopg", "")
    database.engine.dispose()


def test_ranking_matches_the_recorded_baseline(corpus: tuple[Database, str]) -> None:
    """A change in ranking must be deliberate: review it, then run the evaluation with --write."""
    result = evaluation.report(*corpus)
    assert result["access"]["violations"] == 0 and result["access"]["passages_checked"] > 0
    assert result == json.loads(evaluation.BASELINE.read_text())


def test_search_filters_hold_without_row_level_security(corpus: tuple[Database, str]) -> None:
    """The schema owner bypasses the policies, so only the search filters apply here."""
    _, owner_dsn = corpus
    unprotected = Database(owner_dsn.replace("postgresql://", "postgresql+psycopg://"))
    result = evaluation.report(unprotected, owner_dsn)
    unprotected.engine.dispose()
    assert result == json.loads(evaluation.BASELINE.read_text())


def ids(client: object, query: str, **params: object) -> list[str]:
    response = client.get("/api/search", params={"q": query, "method": "full-text", **params})  # type: ignore[attr-defined]
    assert response.status_code == 200, response.text
    return [item["passage_id"] for item in response.json()["items"]]


def test_search_uses_the_version_in_force_on_the_chosen_day(sign_in: SignIn) -> None:
    client = sign_in("usr_agent_01")
    query = "delay threshold business days"
    assert ids(client, query, as_of_date="2026-02-28")[0] == "POL-DELAY@1#3"
    assert ids(client, query, as_of_date="2026-03-01")[0] == "POL-DELAY@2#3"
    assert ids(client, query, as_of_date="2025-06-30") == []
    assert ids(client, query, as_of_date="2026-12-29")[0] == "POL-DELAY@2#3"
    assert ids(client, query)[0] == "POL-DELAY@3#3"


def test_search_respects_organization_and_audience(sign_in: SignIn) -> None:
    secret, foreign = "ask the operations lead", "freight depot pallet"
    assert ids(sign_in("usr_agent_01"), secret) == []
    assert ids(sign_in("usr_reviewer_01"), secret) == ["POL-REVIEW@1#4"]
    assert ids(sign_in("usr_admin_01"), foreign) == []
    assert ids(sign_in("usr_hl_agent_01"), foreign) == ["POL-DELAY@1#2"]


def test_only_published_versions_are_searchable(sign_in: SignIn) -> None:
    client, policy_id = sign_in("usr_admin_01"), new_id()
    upload(client, policy_id, b"## Zebra\nZebra crossing <b>rules</b> need the <quagga number>.")
    assert ids(client, "zebra crossing") == []
    act(client, policy_id, 1, "publish")
    result = client.get("/api/search?q=zebra+crossing&method=full-text").json()
    item = next(i for i in result["items"] if i["policy_id"] == policy_id)
    assert [p["text"] for p in item["snippet"] if p["match"]] == ["Zebra", "crossing"]
    assert (
        "".join(p["text"] for p in item["snippet"])
        == "Zebra crossing <b>rules</b> need the <quagga number>."
    )
    # Text in angle brackets is searchable, although it looks like an HTML tag.
    assert ids(client, "quagga") == [f"{policy_id}@1#1"]
    assert "ts_rank" in result["configuration"] and result["terms"] == ["cross", "zebra"]
    act(client, policy_id, 1, "withdraw")
    assert ids(client, "zebra crossing") == []


@pytest.mark.parametrize(
    "query",
    [
        "hold' | 'x",
        "a:* & !b | (c",
        "\\' OR 1=1; --",
        "50% _ {x} :org_id $1",
        "http://a.example/x?y&z",
        "the and of",
        "🚚",
    ],
)
def test_unusual_queries_are_treated_as_words(sign_in: SignIn, query: str) -> None:
    ids(sign_in("usr_agent_01"), query)


@pytest.mark.parametrize("params", ["", "q=", "q=%20", "q=a%00b", "q=x&limit=21", "q=x&limit=0"])
def test_search_input_is_bounded(sign_in: SignIn, params: str) -> None:
    client = sign_in("usr_agent_01")
    assert client.get(f"/api/search?{params}").status_code == 422
    assert client.get("/api/search", params={"q": "x" * 301}).status_code == 422

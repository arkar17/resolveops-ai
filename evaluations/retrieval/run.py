"""Measure keyword retrieval on the fictional development queries.

From apps/api, with the test database running (see the README):

    uv run python ../../evaluations/retrieval/run.py           # Print the report
    uv run python ../../evaluations/retrieval/run.py --write   # Also replace baseline.json

It builds a new temporary database from the seed corpus, so local changes to policies do
not affect the result. It makes no model or network calls. It never reads held-out data.
"""

import argparse
import hashlib
import json
import os
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

import psycopg
from alembic import command
from alembic.config import Config

from resolveops_api.chunking import CHUNKER
from resolveops_api.db import Database
from resolveops_api.permissions import READABLE_AUDIENCES, Role
from resolveops_api.retrieval import KeywordRetriever, RetrievalScope, Retriever
from resolveops_api.seed import seed
from resolveops_api.seed_data import SEED_POLICIES

HERE = Path(__file__).parent
QUERIES = HERE / "dev-queries.json"
BASELINE = HERE / "baseline.json"
CUTOFFS = (1, 3, 5)
DEPTH = 10

# Fixed before the first run. "selected" is what the application uses.
CONFIGURATIONS = {
    "any-word": KeywordRetriever(min_coverage=0.0),
    "selected": KeywordRetriever(),
    "all-words": KeywordRetriever(min_coverage=1.0),
}


def load_queries(path: Path = QUERIES) -> list[dict[str, Any]]:
    data = json.loads(path.read_text())
    return [data["defaults"] | query for query in data["queries"]]


def evaluate(database: Database, retriever: Retriever, path: Path = QUERIES) -> dict[str, Any]:
    queries = load_queries(path)
    results: dict[str, Any] = {}
    for query in queries:
        scope = RetrievalScope(
            query["org_id"], Role(query["role"]), datetime.fromisoformat(query["as_of"])
        )
        with database.transaction(org_id=scope.org_id, role=scope.role) as db:
            found = retriever.search(db, scope, query["query"], DEPTH).passages
        returned = [p.passage_id for p in found]
        ranks = [returned.index(p) + 1 if p in returned else None for p in query["relevant"]]
        results[query["id"]] = {
            "kind": query["kind"],
            "returned": returned,
            "relevant_ranks": dict(zip(query["relevant"], ranks, strict=True)),
        }

    answerable = [r for r in results.values() if r["relevant_ranks"]]
    unanswerable = [r for r in results.values() if not r["relevant_ranks"]]
    recall = {}
    for k in CUTOFFS:
        shares = [
            sum(rank is not None and rank <= k for rank in r["relevant_ranks"].values())
            / len(r["relevant_ranks"])
            for r in answerable
        ]
        recall[f"recall@{k}"] = round(sum(shares) / len(shares), 3)
    reciprocal = [
        max((1 / rank for rank in r["relevant_ranks"].values() if rank), default=0.0)
        for r in answerable
    ]
    return {
        "method": retriever.name,
        "answerable_queries": len(answerable),
        "relevant_labels": sum(len(r["relevant_ranks"]) for r in answerable),
        **recall,
        f"mrr@{DEPTH}": round(sum(reciprocal) / len(reciprocal), 3),
        "answerable_with_nothing_relevant": sum(value == 0 for value in reciprocal),
        "no_answer_queries": len(unanswerable),
        "no_answer_correctly_empty": sum(not r["returned"] for r in unanswerable),
        "queries": results,
    }


def access_violations(
    database: Database, owner_dsn: str, retriever: Retriever, path: Path = QUERIES
) -> dict[str, int]:
    """Check every returned passage against the stored records, not against the search code."""
    checked = violations = 0
    with psycopg.connect(owner_dsn) as owner:
        for query in load_queries(path):
            as_of, role = datetime.fromisoformat(query["as_of"]), Role(query["role"])
            scope = RetrievalScope(query["org_id"], role, as_of)
            with database.transaction(org_id=scope.org_id, role=role) as db:
                found = retriever.search(db, scope, query["query"], DEPTH).passages
            for passage in found:
                checked += 1
                allowed = owner.execute(
                    """
                    SELECT count(*) FROM policy_passages p
                    JOIN policy_versions v USING (org_id, policy_id, version)
                    JOIN policy_documents d USING (org_id, policy_id)
                    WHERE org_id = %s AND p.passage_id = %s
                      AND d.audience = ANY(%s) AND v.status = 'published'
                      AND tstzrange(v.effective_from, v.effective_to) @> %s::timestamptz
                    """,
                    [
                        query["org_id"],
                        passage.passage_id,
                        [a.value for a in READABLE_AUDIENCES[role]],
                        as_of,
                    ],
                ).fetchone()
                violations += allowed != (1,)
    return {"passages_checked": checked, "violations": violations}


def corpus_facts(owner_dsn: str) -> dict[str, Any]:
    with psycopg.connect(owner_dsn) as owner:
        passages = owner.execute(
            "SELECT org_id, passage_id, content_hash FROM policy_passages ORDER BY 1, 2"
        ).fetchall()
        versions = owner.execute("SELECT count(*) FROM policy_versions").fetchone()
    return {
        "document_versions": versions[0] if versions else 0,
        "passages": len(passages),
        "sha256": hashlib.sha256(json.dumps(passages).encode()).hexdigest(),
        "chunker": CHUNKER,
    }


def report(database: Database, owner_dsn: str) -> dict[str, Any]:
    return {
        "dataset": json.loads(QUERIES.read_text())["dataset"],
        "corpus": corpus_facts(owner_dsn),
        "access": access_violations(database, owner_dsn, CONFIGURATIONS["any-word"]),
        "configurations": {
            name: evaluate(database, retriever) for name, retriever in CONFIGURATIONS.items()
        },
    }


@contextmanager
def temporary_corpus() -> Iterator[tuple[Database, str]]:
    """A new database with only the seed corpus. Gives the API's access and the owner's DSN."""
    port = os.environ.get("TEST_DB_PORT", "55439")
    name = f"eval_{secrets.token_hex(6)}"
    owner_dsn = f"postgresql://resolveops_owner:local-owner@127.0.0.1:{port}/{name}"
    server = f"postgresql://postgres:local-superuser@127.0.0.1:{port}/postgres"
    with psycopg.connect(server, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}" OWNER resolveops_owner')
        try:
            owner_url = owner_dsn.replace("postgresql://", "postgresql+psycopg://")
            config = Config(Path("alembic.ini").resolve())
            config.attributes["url"] = owner_url
            command.upgrade(config, "head")
            seed(owner_url, SEED_POLICIES)
            database = Database(
                owner_url.replace("resolveops_owner:local-owner", "resolveops_app:local-app")
            )
            yield database, owner_dsn
            database.engine.dispose()
        finally:
            admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure keyword retrieval.")
    parser.add_argument("--write", action="store_true", help="replace baseline.json")
    write = parser.parse_args().write
    with temporary_corpus() as (database, owner_dsn):
        result = report(database, owner_dsn)

    print_report(result)
    if write:
        BASELINE.write_text(json.dumps(result, indent=2) + "\n")
        print(f"\nWrote {BASELINE.name}.")


def print_report(result: dict[str, Any]) -> None:
    corpus, access = result["corpus"], result["access"]
    print(
        f"Dataset {result['dataset']}: {corpus['document_versions']} document versions, "
        f"{corpus['passages']} passages, chunker {corpus['chunker']}."
    )
    print(f"Access check: {access['violations']} violations in {access['passages_checked']}.\n")
    columns = ["recall@1", "recall@3", "recall@5", f"mrr@{DEPTH}"]
    print(f"{'configuration':14}" + "".join(f"{c:>10}" for c in columns) + "   no-answer empty")
    for name, values in result["configurations"].items():
        numbers = "".join(f"{values[c]:>10.3f}" for c in columns)
        empty = f"{values['no_answer_correctly_empty']} of {values['no_answer_queries']}"
        print(f"{name:14}{numbers}   {empty}")
    selected = result["configurations"]["selected"]
    print(
        f"\nRecall and MRR are means over {selected['answerable_queries']} answerable queries "
        f"with {selected['relevant_labels']} relevant passages.\n\nSelected configuration "
        f"({selected['method']}), rank of each relevant passage:"
    )
    for query_id, query in selected["queries"].items():
        ranks = query["relevant_ranks"] or f"none expected, {len(query['returned'])} returned"
        print(f"  {query_id:20} {ranks}")


if __name__ == "__main__":
    main()

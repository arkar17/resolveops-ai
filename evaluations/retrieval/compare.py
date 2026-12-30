"""Compare full-text, BM25, semantic and hybrid search on the same policies and queries.

From apps/api, with db-test and qdrant-test running and the model downloaded (see the README):

    uv run python ../../evaluations/retrieval/compare.py           # Print the comparison
    uv run python ../../evaluations/retrieval/compare.py --write   # Also replace comparison.json

It uses the real model and a real Qdrant server, with a new temporary database and
collection. It makes no external calls. It never reads held-out data. The G2 queries and the
G3 additions are reported separately.
"""

import argparse
import json
import os
import platform
import secrets
import statistics
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from resolveops_api.db import Database
from resolveops_api.embedding import MANIFEST, Embedder
from resolveops_api.indexing import Indexer
from resolveops_api.permissions import Role
from resolveops_api.retrieval import (
    CANDIDATES,
    RRF_K,
    IndexRetriever,
    KeywordRetriever,
    RetrievalScope,
    Retriever,
    SearchMethod,
)
from resolveops_api.search_index import INDEX_CONFIG, SearchIndex
from run import (
    CUTOFFS,
    DEPTH,
    HERE,
    QUERIES,
    access_violations,
    corpus_facts,
    evaluate,
    load_queries,
    temporary_corpus,
)

ADDITIONS = HERE / "dev-queries-v2-additions.json"
DATASETS = (QUERIES, ADDITIONS)
COMPARISON = HERE / "comparison.json"
MODEL_DIR = Path(os.environ.get("RESOLVEOPS_MODEL_DIR", ".models"))
WARM_ROUNDS = 20


def test_index() -> SearchIndex:
    port = os.environ.get("TEST_QDRANT_PORT", "56333")
    prefix = f"eval-{secrets.token_hex(4)}"
    return SearchIndex(f"http://127.0.0.1:{port}", "local-index-writer", prefix=prefix)


def build_retrievers(index: SearchIndex, embedder: Embedder) -> dict[str, Retriever]:
    others = (SearchMethod.BM25, SearchMethod.SEMANTIC, SearchMethod.HYBRID)
    return {SearchMethod.FULL_TEXT.value: KeywordRetriever()} | {
        method.value: IndexRetriever(method, index, embedder) for method in others
    }


def quality(database: Database, owner_dsn: str, retrievers: dict[str, Retriever]) -> dict[str, Any]:
    """Everything here is repeatable. Timings are kept apart."""
    datasets = {}
    for path in DATASETS:
        methods = {}
        for name, retriever in retrievers.items():
            result = evaluate(database, retriever, path)
            result["no_answer_passages_returned"] = sum(
                len(q["returned"]) for q in result["queries"].values() if q["kind"] == "no_answer"
            )
            result["access"] = access_violations(database, owner_dsn, retriever, path)
            methods[name] = result
        datasets[json.loads(path.read_text())["dataset"]] = methods
    return datasets


def search_all(database: Database, retriever: Retriever) -> list[tuple[dict[str, Any], float, Any]]:
    """Run every query once. Gives the query, the milliseconds it took and the first result."""
    results = []
    for query in [q for path in DATASETS for q in load_queries(path)]:
        scope = RetrievalScope(
            query["org_id"], Role(query["role"]), datetime.fromisoformat(query["as_of"])
        )
        start = time.perf_counter()
        with database.transaction(org_id=scope.org_id, role=scope.role) as db:
            found = retriever.search(db, scope, query["query"], DEPTH).passages
        results.append((query, (time.perf_counter() - start) * 1000, found[0] if found else None))
    return results


def latency(database: Database, retriever: Retriever) -> dict[str, float]:
    times = sorted(ms for _ in range(WARM_ROUNDS) for _, ms, _ in search_all(database, retriever))
    return {
        "samples": len(times),
        "median_ms": round(statistics.median(times), 1),
        "p95_ms": round(times[int(len(times) * 0.95)], 1),
    }


def top_similarities(database: Database, retriever: Retriever) -> dict[str, dict[str, float]]:
    """How close the best passage is, with and without an answer. Used to judge a cut-off."""
    groups: dict[str, dict[str, float]] = {"answerable": {}, "no_answer": {}}
    for query, _, first in search_all(database, retriever):
        if first is not None:
            group = "answerable" if query["relevant"] else "no_answer"
            groups[group][query["id"]] = round(first.score, 3)
    return groups


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare the four search methods.")
    parser.add_argument("--write", action="store_true", help="replace comparison.json")
    write = parser.parse_args().write
    index = test_index()
    with temporary_corpus() as (database, owner_dsn):
        try:
            start = time.perf_counter()
            embedder = Embedder(MODEL_DIR)
            load = time.perf_counter() - start
            start = time.perf_counter()
            embedder.query("first query")
            first = time.perf_counter() - start
            start = time.perf_counter()
            Indexer(database, index, embedder).run()
            indexing = time.perf_counter() - start
            retrievers = build_retrievers(index, embedder)
            result = {
                "corpus": corpus_facts(owner_dsn),
                "index_config": INDEX_CONFIG,
                "candidates": CANDIDATES,
                "rrf_k": RRF_K,
                "datasets": quality(database, owner_dsn, retrievers),
                "semantic_top_similarity": top_similarities(database, retrievers["semantic"]),
                "timing": {
                    "machine": f"{platform.system()} {platform.machine()}, API code on the host",
                    "model_load_ms": round(load * 1000),
                    "first_query_vector_ms": round(first * 1000, 1),
                    "index_whole_corpus_ms": round(indexing * 1000),
                    "warm_search": {n: latency(database, r) for n, r in retrievers.items()},
                },
                "model_bytes": sum(file["bytes"] for file in MANIFEST["files"].values()),
            }
        finally:
            index.drop()
    print_comparison(result)
    if write:
        COMPARISON.write_text(json.dumps(result, indent=2) + "\n")
        print(f"\nWrote {COMPARISON.name}.")


def print_comparison(result: dict[str, Any]) -> None:
    for dataset, methods in result["datasets"].items():
        any_method = next(iter(methods.values()))
        print(
            f"\n{dataset}: {any_method['answerable_queries']} answerable queries, "
            f"{any_method['no_answer_queries']} no-answer queries"
        )
        columns = [f"recall@{k}" for k in CUTOFFS] + [f"mrr@{DEPTH}"]
        print(
            f"{'method':11}" + "".join(f"{c:>10}" for c in columns) + "   no-answer empty  access"
        )
        for name, m in methods.items():
            print(
                f"{name:11}"
                + "".join(f"{m[c]:>10.3f}" for c in columns)
                + f"   {m['no_answer_correctly_empty']} of {m['no_answer_queries']}"
                + f"{'':10}{m['access']['violations']} of {m['access']['passages_checked']}"
            )
        print("\nRank of each relevant passage, or how many passages a no-answer query returned:")
        print(f"{'query':22}" + "".join(f"{name:>16}" for name in methods))
        for query_id in any_method["queries"]:
            cells = []
            for m in methods.values():
                q = m["queries"][query_id]
                ranks = [str(r or "-") for r in q["relevant_ranks"].values()]
                cells.append(", ".join(ranks) if ranks else f"({len(q['returned'])})")
            print(f"{query_id:22}" + "".join(f"{cell:>16}" for cell in cells))
    print("\nSemantic similarity of the first result:")
    for group, values in result["semantic_top_similarity"].items():
        print(f"  {group}: {min(values.values())} to {max(values.values())}")
    print("\nTiming:", json.dumps(result["timing"], indent=2))


if __name__ == "__main__":
    main()

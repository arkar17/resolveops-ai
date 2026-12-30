"""Evidence for the review: the text of every policy passage, and a second check of quotations.

It asks no model and changes no result. From apps/api, with db-test and qdrant-test running:

    uv run python ../../evaluations/policy-answer-v2/evidence.py

It was written after the first four requests, so it is not part of the frozen version.
"""

import json
from typing import Any

import psycopg

import v2_eval
from spend_ledger import Ledger


def squeezed(text: str) -> str:
    """Different spaces and line breaks are allowed, as in the application."""
    return " ".join(text.split())


def quotations(result: dict[str, Any]) -> list[tuple[str, str]]:
    """Also from a refused output, if it can be read at all."""
    claims = result["claims"]
    if result["refused"]:
        try:
            claims = json.loads(result["refused_output"] or "")["claims"]
        except ValueError, KeyError, TypeError:
            return []
    return [(c["passage_id"], c["quote"]) for claim in claims for c in claim["citations"]]


def exact(texts: dict[str, str], quotes: list[tuple[str, str]]) -> int:
    return sum(squeezed(q) in squeezed(texts.get(p, "")) for p, q in quotes if q.strip())


def main() -> None:
    with v2_eval.corpus() as where, psycopg.connect(where.owner_dsn) as owner:
        rows = owner.execute("SELECT passage_id, text FROM policy_passages ORDER BY 1").fetchall()
    texts: dict[str, str] = dict(rows)
    path = v2_eval.LEDGER.parent / "passages.json"
    path.write_text(json.dumps(texts, indent=2, ensure_ascii=False) + "\n")
    results = v2_eval.reviewed(Ledger.read(v2_eval.LEDGER))
    for name, refused in (("shown", False), ("refused", True)):
        quotes = [q for r in results if r["refused"] is refused for q in quotations(r)]
        print(f"Exact quotations in {name} answers: {exact(texts, quotes)} of {len(quotes)}")


if __name__ == "__main__":
    main()

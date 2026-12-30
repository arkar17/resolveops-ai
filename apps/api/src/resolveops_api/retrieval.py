"""Policy search with four methods. All of them apply the same access and date rules.

- full-text: PostgreSQL only
- bm25, semantic: Qdrant proposes passages, and PostgreSQL checks each one
- hybrid: both of those lists, joined by reciprocal rank fusion
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import Any, Protocol

from sqlalchemy import text
from sqlalchemy.orm import Session

from resolveops_api.embedding import Embedder
from resolveops_api.permissions import READABLE_AUDIENCES, Role
from resolveops_api.search_index import SearchIndex

logger = logging.getLogger("resolveops.retrieval")

MAX_RESULTS = 20
# Uploads cannot contain these characters, so they cannot be confused with document text.
MATCH_START, MATCH_END = "\x02", "\x03"
# Stands in for "<" while PostgreSQL makes the snippet, because it removes HTML tags.
LESS_THAN = "\x04"
# Both were fixed before the first evaluation, and were not tuned.
CANDIDATES = 50  # Passages taken from each method before fusion.
RRF_K = 60  # The usual constant. A larger value makes the top ranks matter less.


class SearchMethod(StrEnum):
    FULL_TEXT = "full-text"
    BM25 = "bm25"
    SEMANTIC = "semantic"
    HYBRID = "hybrid"


class IndexNotReady(Exception):
    """The search index does not match PostgreSQL for this search. Try again soon."""


@dataclass(frozen=True)
class RetrievalScope:
    """What a search may see. Every search needs one; there is no unfiltered search."""

    org_id: str
    role: Role
    as_of: datetime


@dataclass(frozen=True)
class RetrievedPassage:
    passage_id: str
    policy_id: str
    version: int
    title: str
    section: str
    heading: str | None
    text: str
    marked_text: str  # An extract of the text, with MATCH_START and MATCH_END around matches.
    score: float
    effective_from: datetime
    effective_to: datetime | None


@dataclass(frozen=True)
class RetrievalResult:
    terms: list[str]
    passages: list[RetrievedPassage]


class Retriever(Protocol):
    @property
    def name(self) -> str: ...

    def search(
        self, db: Session, scope: RetrievalScope, query: str, limit: int
    ) -> RetrievalResult: ...


# Applies access and date filters before anything is matched or ranked.
ELIGIBLE = """
    WITH eligible AS MATERIALIZED (
        SELECT p.passage_id, p.policy_id, p.version, p.section, p.heading, p.text,
               p.search_vector, p.content_hash, v.title, v.effective_from, v.effective_to
        FROM policy_passages p
        JOIN policy_versions v USING (org_id, policy_id, version)
        JOIN policy_documents d USING (org_id, policy_id)
        WHERE org_id = :org_id
          AND d.audience = ANY(:audiences)
          AND v.status = 'published'
          AND v.effective_from <= :as_of
          AND (v.effective_to IS NULL OR v.effective_to > :as_of)
    )
"""
SEARCH = text(
    f"""
    {ELIGIBLE}, matching AS (
        SELECT eligible.*,
               ts_rank(search_vector, CAST(:any_term AS tsquery), 1) AS score,
               (SELECT count(*) FROM unnest(CAST(:terms AS text[])) AS term
                WHERE term = ANY(tsvector_to_array(search_vector))) AS matched_terms
        FROM eligible
        WHERE search_vector @@ CAST(:any_term AS tsquery)
    ), best AS (
        SELECT * FROM matching
        WHERE matched_terms >= :min_coverage * cardinality(CAST(:terms AS text[]))
        ORDER BY score DESC, passage_id
        LIMIT :limit
    )
    SELECT passage_id, policy_id, version, title, section, heading, text, score,
           effective_from, effective_to,
           ts_headline('english', translate(text, '<', :less_than),
                       CAST(:any_term AS tsquery), :headline) AS marked_text
    FROM best
    ORDER BY score DESC, passage_id
    """  # noqa: S608 - built only from constants
)
# The same rules again, for passages that the search index proposed.
CHECK = text(
    f"""
    {ELIGIBLE}
    SELECT passage_id, policy_id, version, title, section, heading, text, content_hash,
           effective_from, effective_to,
           ts_headline('english', translate(text, '<', :less_than),
                       CAST(:any_term AS tsquery), :headline) AS marked_text
    FROM eligible
    WHERE passage_id = ANY(:passage_ids)
    """  # noqa: S608 - built only from constants
)
# For this scope: the versions that PostgreSQL permits, and those that the index would use.
INDEX_STATE = text(
    """
    SELECT 'permitted' AS side, v.policy_id, v.version, NULL AS status, NULL AS updated_at
    FROM policy_versions v JOIN policy_documents d USING (org_id, policy_id)
    WHERE org_id = :org_id AND d.audience = ANY(:audiences) AND v.status = 'published'
      AND v.effective_from <= :as_of AND (v.effective_to IS NULL OR v.effective_to > :as_of)
    UNION ALL
    SELECT 'indexed', i.policy_id, i.version, i.status, i.updated_at
    FROM policy_index_versions i JOIN policy_documents d USING (org_id, policy_id)
    WHERE org_id = :org_id AND d.audience = ANY(:audiences) AND i.index_name = :index_name
      AND i.effective_from <= :as_of AND (i.effective_to IS NULL OR i.effective_to > :as_of)
    """
)
PERMITTED = text(
    """
    SELECT v.policy_id, v.version
    FROM policy_versions v JOIN policy_documents d USING (org_id, policy_id)
    WHERE org_id = :org_id AND d.audience = ANY(:audiences) AND v.status = 'published'
      AND v.effective_from <= :as_of AND (v.effective_to IS NULL OR v.effective_to > :as_of)
    """
)
HEADLINE = f"StartSel={MATCH_START}, StopSel={MATCH_END}, MaxWords=45, MinWords=20"
# Longer, because a passage with the same meaning may contain none of the search words.
LONG_HEADLINE = f"StartSel={MATCH_START}, StopSel={MATCH_END}, MaxWords=60, MinWords=45"


@dataclass(frozen=True)
class KeywordRetriever:
    """PostgreSQL English full-text search, ranked with ts_rank. This is not BM25.

    A passage matches when it contains at least min_coverage of the distinct query words,
    after stemming and removing common words. ts_rank does not consider how rare a word is.
    """

    min_coverage: float = 0.5

    @property
    def name(self) -> str:
        return f"postgresql-fts-english/ts_rank-1/coverage-{self.min_coverage:g}"

    def search(self, db: Session, scope: RetrievalScope, query: str, limit: int) -> RetrievalResult:
        check_limit(limit)
        terms = query_terms(db, query)
        if not terms:
            return RetrievalResult([], [])
        rows = db.execute(
            SEARCH,
            {
                **scope_values(scope),
                "terms": terms,
                "any_term": " | ".join(_quote(term) for term in terms),
                "min_coverage": self.min_coverage,
                "headline": HEADLINE,
                "less_than": LESS_THAN,
                "limit": limit,
            },
        ).mappings()
        return RetrievalResult(
            terms,
            [
                RetrievedPassage(
                    **{**row, "marked_text": row["marked_text"].replace(LESS_THAN, "<")}
                )
                for row in rows
            ],
        )


@dataclass(frozen=True)
class IndexRetriever:
    """BM25, semantic or hybrid search with Qdrant.

    1. Check that the index matches PostgreSQL for this user and time.
    2. Ask Qdrant for candidates. The filter is part of each query.
    3. Check every candidate in PostgreSQL, and read the text from there.
    4. Check the index again, in case it changed during the search.
    5. Only then join the lists.
    """

    method: SearchMethod
    index: SearchIndex
    embedder: Embedder | None  # BM25 does not need the model.

    @property
    def name(self) -> str:
        return {
            SearchMethod.BM25: "qdrant-bm25-english/k1.2-b0.75",
            SearchMethod.SEMANTIC: "qdrant-dense/bge-small-en-v1.5/cosine-exact",
            SearchMethod.HYBRID: f"qdrant-hybrid/rrf-{RRF_K}(bm25,dense)/top-{CANDIDATES}",
        }[self.method]

    def search(self, db: Session, scope: RetrievalScope, query: str, limit: int) -> RetrievalResult:
        check_limit(limit)
        terms = query_terms(db, query)
        state = self._ready_state(db, scope)
        if not state:
            return RetrievalResult(terms, [])
        lists = self.index.search(
            scope,
            CANDIDATES,
            words=None if self.method == SearchMethod.SEMANTIC else query,
            vector=None if self.method == SearchMethod.BM25 else self._vector(query),
        )
        permitted = check_passages(
            db, scope, terms, {c.passage_id for found in lists for c in found}
        )
        if self._ready_state(db, scope) != state:
            raise IndexNotReady
        rankings = []
        for found in lists:
            valid = [
                c
                for c in found
                if c.passage_id in permitted and permitted[c.passage_id][0] == c.content_hash
            ]
            if len(valid) != len(found):
                logger.warning("the search index proposed passages that PostgreSQL refused")
            rankings.append([(c.passage_id, c.score) for c in valid])
        ranked = (
            fuse([[passage_id for passage_id, _ in ranking] for ranking in rankings])
            if self.method == SearchMethod.HYBRID
            else rankings[0]
        )
        return RetrievalResult(
            terms, [replace(permitted[i][1], score=score) for i, score in ranked[:limit]]
        )

    def _vector(self, query: str) -> list[float]:
        if self.embedder is None:
            raise ValueError("this method needs the embedding model")
        return self.embedder.query(query)

    def _ready_state(self, db: Session, scope: RetrievalScope) -> frozenset[Any]:
        rows = db.execute(INDEX_STATE, {**scope_values(scope), "index_name": self.index.name}).all()
        permitted = {(r.policy_id, r.version) for r in rows if r.side == "permitted"}
        indexed = [r for r in rows if r.side == "indexed"]
        if {(r.policy_id, r.version) for r in indexed} != permitted or any(
            r.status != "ready" for r in indexed
        ):
            raise IndexNotReady
        return frozenset((r.policy_id, r.version, r.updated_at) for r in indexed)


def check_passages(
    db: Session, scope: RetrievalScope, terms: list[str], passage_ids: set[str]
) -> dict[str, tuple[str, RetrievedPassage]]:
    """The passages among these that this user may read now, each with the hash of its content."""
    rows = db.execute(
        CHECK,
        {
            **scope_values(scope),
            "passage_ids": sorted(passage_ids),
            "any_term": " | ".join(_quote(term) for term in terms),
            "headline": LONG_HEADLINE,
            "less_than": LESS_THAN,
        },
    ).mappings()
    checked = {}
    for row in rows:
        values = dict(row)
        content_hash = values.pop("content_hash")
        values["marked_text"] = values["marked_text"].replace(LESS_THAN, "<")
        checked[values["passage_id"]] = (content_hash, RetrievedPassage(**values, score=0.0))
    return checked


def fuse(rankings: Sequence[Sequence[str]]) -> list[tuple[str, float]]:
    """Reciprocal rank fusion: each list adds 1 / (RRF_K + rank) to a passage's score.

    It uses positions only, because BM25 and vector scores are not comparable.
    """
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, passage_id in enumerate(ranking, start=1):
            scores[passage_id] = scores.get(passage_id, 0.0) + 1 / (RRF_K + rank)
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


def check_limit(limit: int) -> None:
    if not 1 <= limit <= MAX_RESULTS:
        raise ValueError(f"limit must be between 1 and {MAX_RESULTS}")


def scope_values(scope: RetrievalScope) -> dict[str, Any]:
    return {
        "org_id": scope.org_id,
        "audiences": [a.value for a in READABLE_AUDIENCES[scope.role]],
        "as_of": scope.as_of,
    }


def permitted_versions(db: Session, scope: RetrievalScope) -> frozenset[tuple[str, int]]:
    """Every policy version that this user may use at this time."""
    rows = db.execute(PERMITTED, scope_values(scope))
    return frozenset((row.policy_id, row.version) for row in rows)


def query_terms(db: Session, query: str) -> list[str]:
    terms: list[str] = db.execute(
        text("SELECT tsvector_to_array(to_tsvector('english', :query))"), {"query": query}
    ).scalar_one()
    return terms


def _quote(term: str) -> str:
    """Quote a word for tsquery, so that punctuation in it cannot act as an operator."""
    escaped = term.replace("\\", "\\\\").replace("'", "''")
    return f"'{escaped}'"

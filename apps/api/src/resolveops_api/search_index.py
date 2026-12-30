"""The Qdrant index of published policy passages. PostgreSQL stays the authority.

The index only proposes passage IDs. retrieval.py checks each one in PostgreSQL before any
text is returned.
"""

import hashlib
import json
import uuid
import warnings
from collections import Counter
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import httpx
from qdrant_client import QdrantClient
from qdrant_client import models as q
from qdrant_client.http.exceptions import ApiException

from resolveops_api.embedding import DIMENSIONS, MANIFEST, MAX_TOKENS, MODEL_NAME, QUERY_INSTRUCTION
from resolveops_api.permissions import READABLE_AUDIENCES

if TYPE_CHECKING:
    from resolveops_api.retrieval import RetrievalScope

# Everything that changes what the index contains. A change gives a new index name, so
# vectors from two configurations can never be mixed or compared.
INDEX_CONFIG: dict[str, Any] = {
    "layout": 1,
    "embedding": {
        "model": MODEL_NAME,
        "files": {name: file["sha256"] for name, file in MANIFEST["files"].items()},
        "dimensions": DIMENSIONS,
        "max_tokens": MAX_TOKENS,
        "pooling": "first token, normalized",
        "query_instruction": QUERY_INSTRUCTION,
        "passage_text": "heading, new line, text",
    },
    "bm25": {"tokenizer": "word", "lowercase": True, "stemmer": "english", "stopwords": "english"},
}
VECTOR = "dense"
CONTENT = "content"
NAMESPACE = uuid.UUID("5f0c6f0e-6d0b-4b52-9a53-3d1f6a1c7a11")
OPEN_END = 2**53 - 1  # Stands for "no end date". Qdrant compares ranges as 64-bit floats.
UPSERT_BATCH = 64
LOOPBACK = {"127.0.0.1", "::1", "localhost"}


class SearchUnavailable(Exception):
    """Qdrant or the model cannot be used now."""


class IndexMismatch(Exception):
    """The collection was not built with this configuration."""


@dataclass(frozen=True)
class VersionKey:
    org_id: str
    policy_id: str
    version: int


@dataclass(frozen=True)
class IndexedPassage:
    passage_id: str
    content: str
    content_hash: str
    vector: list[float]


@dataclass(frozen=True)
class Candidate:
    passage_id: str
    content_hash: str
    score: float


def instant(value: datetime | None) -> int:
    """Whole microseconds since 1970, which a 64-bit float holds exactly."""
    if value is None:
        return OPEN_END
    return (value - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(microseconds=1)


def equals(key: str, value: str | int) -> q.FieldCondition:
    return q.FieldCondition(key=key, match=q.MatchValue(value=value))


def scope_filter(scope: RetrievalScope) -> q.Filter:
    """The access and date rules. Every query uses this filter; there is no other way in."""
    as_of = instant(scope.as_of)
    audiences: list[str] = [a.value for a in READABLE_AUDIENCES[scope.role]]
    return q.Filter(
        must=[
            equals("org_id", scope.org_id),
            q.FieldCondition(key="audience", match=q.MatchAny(any=audiences)),
            equals("status", "published"),
            q.FieldCondition(key="effective_from", range=q.Range(lte=as_of)),
            q.FieldCondition(key="effective_to", range=q.Range(gt=as_of)),
        ]
    )


def version_filter(key: VersionKey) -> q.Filter:
    return q.Filter(
        must=[
            equals("org_id", key.org_id),
            equals("policy_id", key.policy_id),
            equals("version", key.version),
        ]
    )


@contextmanager
def qdrant_errors() -> Iterator[None]:
    try:
        yield
    except (ApiException, httpx.HTTPError) as error:
        raise SearchUnavailable(type(error).__name__) from error


class SearchIndex:
    def __init__(
        self,
        url: str,
        api_key: str | None = None,
        *,
        prefix: str = "policy-passages",
        config: dict[str, Any] = INDEX_CONFIG,
        timeout: int = 5,
    ) -> None:
        # The version check would contact Qdrant here, and the API must start without it.
        with warnings.catch_warnings():
            if urlsplit(url).hostname in LOOPBACK:
                # Nothing leaves this computer. For any other host, the warning is right.
                warnings.filterwarnings("ignore", "Api key is used with an insecure connection")
            self.client = QdrantClient(
                url=url, api_key=api_key, timeout=timeout, check_compatibility=False
            )
        self.config = config
        digest = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()
        self.name = f"{prefix}-{digest[:12]}"

    # Reading

    def search(
        self, scope: RetrievalScope, limit: int, *, words: str | None, vector: list[float] | None
    ) -> list[list[Candidate]]:
        """One ranked list for the BM25 words, then one for the vector, if given."""
        allowed = scope_filter(scope)
        requests: list[q.QueryRequest] = []
        common: dict[str, Any] = {
            "filter": allowed,
            "limit": limit,
            "with_payload": ["org_id", "passage_id", "content_hash"],
        }
        if words is not None:
            requests.append(
                q.QueryRequest(
                    query=q.TextQuery(text=q.TextQueryInput(query=words)),
                    using=CONTENT,
                    # Word statistics come only from passages that this user may read. The
                    # default would mix in other organizations and restricted documents.
                    params=q.SearchParams(idf=q.IdfCorpusParams(corpus=allowed)),
                    **common,
                )
            )
        if vector is not None:
            requests.append(
                q.QueryRequest(
                    query=q.NearestQuery(nearest=vector),
                    using=VECTOR,
                    # Compare with every permitted passage. Results are complete and repeatable.
                    params=q.SearchParams(exact=True),
                    **common,
                )
            )
        with qdrant_errors():
            answers = self.client.query_batch_points(self.name, requests)
        lists = []
        for answer in answers:
            found = [
                Candidate(p.payload["passage_id"], p.payload["content_hash"], p.score)
                for p in answer.points
                if p.payload and p.payload["org_id"] == scope.org_id
            ]
            # Equal scores are ordered by passage ID, so results are repeatable.
            lists.append(sorted(found, key=lambda c: (-c.score, c.passage_id)))
        return lists

    # Writing, used only by the indexer

    def exists(self) -> bool:
        with qdrant_errors():
            return self.client.collection_exists(self.name)

    def check(self) -> None:
        with qdrant_errors():
            info = self.client.get_collection(self.name)
        vectors = info.config.params.vectors
        size = vectors[VECTOR].size if isinstance(vectors, dict) and VECTOR in vectors else None
        if info.config.metadata != self.config or size != DIMENSIONS:
            raise IndexMismatch(f"Collection {self.name} has a different configuration.")

    def create(self) -> None:
        with qdrant_errors():
            self.client.create_collection(
                self.name,
                vectors_config={
                    VECTOR: q.VectorParams(size=DIMENSIONS, distance=q.Distance.COSINE)
                },
                metadata=self.config,
            )
            fields: dict[str, Any] = {
                "org_id": q.KeywordIndexParams(type=q.KeywordIndexType.KEYWORD, is_tenant=True),
                "policy_id": q.PayloadSchemaType.KEYWORD,
                "version": q.PayloadSchemaType.INTEGER,
                "audience": q.PayloadSchemaType.KEYWORD,
                "status": q.PayloadSchemaType.KEYWORD,
                "effective_from": q.PayloadSchemaType.INTEGER,
                "effective_to": q.PayloadSchemaType.INTEGER,
                CONTENT: q.TextIndexParams(
                    type=q.TextIndexType.TEXT,
                    tokenizer=q.TokenizerType.WORD,
                    lowercase=True,
                    stemmer=q.SnowballParams(
                        type=q.Snowball.SNOWBALL, language=q.SnowballLanguage.ENGLISH
                    ),
                    stopwords=q.Language.ENGLISH,
                    scoring=True,
                ),
            }
            for field, schema in fields.items():
                self.client.create_payload_index(self.name, field, schema, wait=True)

    def drop(self) -> None:
        with qdrant_errors():
            self.client.delete_collection(self.name)

    def count(self, key: VersionKey | None = None) -> int:
        with qdrant_errors():
            return self.client.count(
                self.name, version_filter(key) if key else None, exact=True
            ).count

    def counts(self) -> Counter[VersionKey]:
        found: Counter[VersionKey] = Counter()
        offset = None
        while True:
            with qdrant_errors():
                points, offset = self.client.scroll(
                    self.name,
                    limit=1000,
                    offset=offset,
                    with_payload=["org_id", "policy_id", "version"],
                )
            for point in points:
                payload = point.payload or {}
                found[VersionKey(payload["org_id"], payload["policy_id"], payload["version"])] += 1
            if offset is None:
                return found

    def write(
        self,
        key: VersionKey,
        audience: str,
        starts: datetime,
        ends: datetime | None,
        passages: Sequence[IndexedPassage],
    ) -> None:
        """Add one version. The IDs are fixed, so writing it again replaces the same points."""
        points = [
            q.PointStruct(
                id=str(uuid.uuid5(NAMESPACE, f"{key.org_id}/{p.passage_id}")),
                vector={VECTOR: p.vector},
                payload={
                    "org_id": key.org_id,
                    "policy_id": key.policy_id,
                    "version": key.version,
                    "passage_id": p.passage_id,
                    "content_hash": p.content_hash,
                    "audience": audience,
                    "status": "published",
                    "effective_from": instant(starts),
                    "effective_to": instant(ends),
                    CONTENT: p.content,
                },
            )
            for p in passages
        ]
        with qdrant_errors():
            for start in range(0, len(points), UPSERT_BATCH):
                self.client.upsert(self.name, points[start : start + UPSERT_BATCH], wait=True)

    def change_end(self, key: VersionKey, ends: datetime | None) -> None:
        with qdrant_errors():
            self.client.set_payload(
                self.name, {"effective_to": instant(ends)}, points=version_filter(key), wait=True
            )

    def remove(self, key: VersionKey) -> None:
        with qdrant_errors():
            self.client.delete(self.name, version_filter(key), wait=True)

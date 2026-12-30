"""Keep the search index in step with the published policies in PostgreSQL.

    python -m resolveops_api.indexing             # Bring the index up to date, then stop
    python -m resolveops_api.indexing --watch     # Keep it up to date (the "indexer" service)
    python -m resolveops_api.indexing --rebuild   # Empty the index and build it again
    python -m resolveops_api.indexing --status    # Show what is indexed; change nothing

Each run compares PostgreSQL with policy_index_versions, the record of what was written to
Qdrant, and repairs the difference. Running it again, or after a crash, is always safe:

- A version is recorded as "writing" before its passages are sent, and as "ready" after
  they are counted. Search refuses to answer while a version that it needs is not ready.
- Passage IDs give fixed Qdrant IDs, so a repeated write replaces and never duplicates.
"""

import argparse
import logging
import signal
import time
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from resolveops_api.config import IndexerSettings
from resolveops_api.db import Database
from resolveops_api.documents import lock_document
from resolveops_api.embedding import DIMENSIONS, MODEL_NAME, Embedder
from resolveops_api.models import (
    Organization,
    PolicyDocument,
    PolicyIndexVersion,
    PolicyPassage,
    PolicyVersion,
)
from resolveops_api.search_index import (
    IndexedPassage,
    SearchIndex,
    SearchUnavailable,
    VersionKey,
)

logger = logging.getLogger("resolveops.indexer")
HEALTHY = Path("/tmp/indexer-healthy")  # noqa: S108 - an empty marker inside the container
WATCH_SECONDS = 2


class Indexer:
    def __init__(self, database: Database, index: SearchIndex, embedder: Embedder) -> None:
        self.database, self.index, self.embedder = database, index, embedder

    def run(self, *, rebuild: bool = False) -> dict[str, int]:
        done = {"written": 0, "dates_changed": 0, "removed": 0}
        with self.database.transaction(role="indexer") as guard:
            # Only one indexer works at a time. The lock ends with this transaction.
            guard.execute(select(func.pg_advisory_xact_lock(func.hashtext(self.index.name))))
            organizations = list(guard.scalars(select(Organization.org_id)))
            self._prepare(organizations, rebuild)
            for org_id in organizations:
                self._sync(org_id, done)
        return done

    def _prepare(self, organizations: list[str], rebuild: bool) -> None:
        exists = self.index.exists()
        if rebuild or not exists:
            # Search must stop trusting the index before it is emptied.
            self._distrust(organizations)
            if exists:
                self.index.drop()
            self.index.create()
            return
        self.index.check()
        recorded = {k: row for org in organizations for k, row in self._records(org).items()}
        if self.index.count() == sum(row.passages for row in recorded.values()):
            return
        # An interrupted write, a lost volume or a restored backup.
        stored = self.index.counts()
        for key in stored.keys() - recorded.keys():
            self.index.remove(key)
        for key, row in recorded.items():
            if stored[key] != row.passages:
                self._distrust([key.org_id], key)

    def _distrust(self, organizations: list[str], key: VersionKey | None = None) -> None:
        for org_id in organizations:
            with self.database.transaction(org_id=org_id, role="admin") as db:
                for row in db.scalars(self._select(org_id)):
                    if key is None or (row.policy_id, row.version) == (key.policy_id, key.version):
                        row.status = "writing"

    def _select(self, org_id: str):  # type: ignore[no-untyped-def]
        return select(PolicyIndexVersion).where(
            PolicyIndexVersion.org_id == org_id, PolicyIndexVersion.index_name == self.index.name
        )

    def _records(self, org_id: str) -> dict[VersionKey, PolicyIndexVersion]:
        with self.database.transaction(org_id=org_id, role="admin") as db:
            return {
                VersionKey(org_id, r.policy_id, r.version): r
                for r in db.scalars(self._select(org_id))
            }

    def _sync(self, org_id: str, done: dict[str, int]) -> None:
        recorded = self._records(org_id)
        with self.database.transaction(org_id=org_id, role="admin") as db:
            published = {
                VersionKey(org_id, v.policy_id, v.version): v.effective_to
                for v in db.scalars(
                    select(PolicyVersion).where(
                        PolicyVersion.org_id == org_id, PolicyVersion.status == "published"
                    )
                )
            }
        # Removing comes first, because showing too little is safer than showing too much.
        for key in recorded.keys() - published.keys():
            self._remove(key)
            done["removed"] += 1
        for key, ends in published.items():
            row = recorded.get(key)
            if row is None or row.status != "ready":
                self._write(key)
                done["written"] += 1
            elif row.effective_to != ends:
                self._change_end(key)
                done["dates_changed"] += 1

    def _remove(self, key: VersionKey) -> None:
        with self.database.transaction(org_id=key.org_id, role="admin") as db:
            lock_document(db, key.org_id, key.policy_id)
            self.index.remove(key)
            if row := db.get(PolicyIndexVersion, self._primary(key)):
                db.delete(row)

    def _change_end(self, key: VersionKey) -> None:
        with self.database.transaction(org_id=key.org_id, role="admin") as db:
            lock_document(db, key.org_id, key.policy_id)
            version = db.get_one(PolicyVersion, (key.org_id, key.policy_id, key.version))
            self.index.change_end(key, version.effective_to)
            row = db.get_one(PolicyIndexVersion, self._primary(key))
            row.effective_to, row.updated_at = version.effective_to, datetime.now(UTC)

    def _write(self, key: VersionKey) -> None:
        with self.database.transaction(org_id=key.org_id, role="admin") as db:
            version = db.get_one(PolicyVersion, (key.org_id, key.policy_id, key.version))
            document = db.get_one(PolicyDocument, (key.org_id, key.policy_id))
            passages = db.scalars(
                select(PolicyPassage)
                .where(
                    PolicyPassage.org_id == key.org_id,
                    PolicyPassage.policy_id == key.policy_id,
                    PolicyPassage.version == key.version,
                )
                .order_by(PolicyPassage.position)
            ).all()
            values = {
                "status": "writing",
                "effective_from": version.effective_from,
                "effective_to": version.effective_to,
                "passages": len(passages),
                "truncated_passages": 0,
                "embedding_model": MODEL_NAME,
                "dimensions": DIMENSIONS,
                "chunker": version.chunker,
                "updated_at": datetime.now(UTC),
            }
            names = ("org_id", "policy_id", "version", "index_name")
            primary = dict(zip(names, self._primary(key), strict=True))
            db.execute(
                insert(PolicyIndexVersion)
                .values(**primary, **values)
                .on_conflict_do_update(index_elements=list(names), set_=values)
            )
        # Passages never change, so the slow part needs no lock.
        contents = [f"{p.heading}\n{p.text}" if p.heading else p.text for p in passages]
        vectors, truncated = self.embedder.passages(contents)
        indexed = [
            IndexedPassage(p.passage_id, content, p.content_hash, vector)
            for p, content, vector in zip(passages, contents, vectors, strict=True)
        ]
        with self.database.transaction(org_id=key.org_id, role="admin") as db:
            lock_document(db, key.org_id, key.policy_id)
            version = db.get_one(PolicyVersion, (key.org_id, key.policy_id, key.version))
            if version.status != "published":
                return  # Withdrawn meanwhile. The next run removes the record.
            self.index.write(
                key, document.audience, version.effective_from, version.effective_to, indexed
            )
            if self.index.count(key) != len(indexed):
                raise SearchUnavailable("The index does not hold every passage that was written.")
            row = db.get_one(PolicyIndexVersion, self._primary(key))
            row.status, row.truncated_passages = "ready", truncated
            row.effective_to, row.updated_at = version.effective_to, datetime.now(UTC)

    def _primary(self, key: VersionKey) -> tuple[str, str, int, str]:
        return key.org_id, key.policy_id, key.version, self.index.name

    def status(self) -> None:
        print(f"Index {self.index.name}\nModel {MODEL_NAME}, {DIMENSIONS} dimensions")
        with self.database.transaction(role="indexer") as db:
            organizations = list(db.scalars(select(Organization.org_id)))
        for org_id in organizations:
            for key, row in sorted(self._records(org_id).items(), key=lambda i: str(i[0])):
                print(
                    f"{org_id}  {key.policy_id}@{key.version}  {row.status}  "
                    f"{row.passages} passages, {row.truncated_passages} cut short, {row.chunker}"
                )


def watch(indexer: Indexer) -> None:
    failing = False
    while True:
        try:
            done = indexer.run()
            if any(done.values()) or failing:
                logger.info("index up to date: %s", done)
            failing = False
            HEALTHY.touch()
        except Exception as error:
            # Keep trying. Until it works, semantic search answers "not ready".
            HEALTHY.unlink(missing_ok=True)
            if not failing:
                logger.warning("indexing failed, retrying: %s", type(error).__name__)
            failing = True
        time.sleep(WATCH_SECONDS)


def main() -> None:
    parser = argparse.ArgumentParser(description="Keep the policy search index up to date.")
    action = parser.add_mutually_exclusive_group()
    for name in ("watch", "rebuild", "status"):
        action.add_argument(f"--{name}", action="store_true")
    options = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    # Without this, a container would wait 10 seconds before it stops.
    signal.signal(signal.SIGTERM, lambda *_: exit(0))

    settings = IndexerSettings()
    index = SearchIndex(settings.qdrant_url, settings.qdrant_api_key.get_secret_value(), timeout=30)
    database = Database(settings.database_url.get_secret_value())
    indexer = Indexer(database, index, Embedder(settings.model_dir))
    if options.watch:
        watch(indexer)
    elif options.status:
        indexer.status()
    else:
        print(f"Index {index.name}: {indexer.run(rebuild=options.rebuild)}")


if __name__ == "__main__":
    main()

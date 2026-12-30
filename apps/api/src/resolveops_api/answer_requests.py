"""One lasting reservation for each submitted question.

    reserved --> sent --> finished
        |          `----> discarded (the user's access changed)
        `--> finished (no model was needed)

"sent" is stored BEFORE the model is asked, and nothing leads back from it. So one key reaches
the model at most once. This is not "exactly once": after a crash the model may have been asked
or not, and nobody can tell. Such a request is reported as unknown and is never sent again.

A worker that stops loses its reservation when busy_until passes:
- reserved: nothing was sent, so a repeat starts again with a new attempt number. The old
  worker, if it is only slow, can then no longer send or save.
- sent: the outcome is unknown. If the old worker is only slow, it can still save its answer.
"""

import hashlib
import json
import logging
import secrets
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from resolveops_api.auth import Identity
from resolveops_api.db import Database
from resolveops_api.errors import ApiError
from resolveops_api.generation import Generation, Generator, Prompt
from resolveops_api.models import AnswerRequest
from resolveops_api.repeats import key_reused, record_id

logger = logging.getLogger("resolveops.answers")

# Longer than a search and a model call together. The provider's own limits are 20 seconds.
BUSY = timedelta(seconds=120)


def in_progress() -> ApiError:
    return ApiError(409, "in_progress", "This question is still being answered. Try again soon.")


def outcome_unknown() -> ApiError:
    return ApiError(
        409,
        "outcome_unknown",
        "The answer to this question was lost, and it was not sent again. You can ask again as a "
        "new question.",
    )


def access_changed() -> ApiError:
    return ApiError(409, "access_changed", "Your access has changed. Ask again.")


@dataclass(frozen=True)
class Reservation:
    database: Database
    identity: Identity
    key_hash: str
    answer_id: str
    attempt: int
    finished: bool = False

    def mark_sent(self) -> None:
        """Commit this before the model is asked. It succeeds once for each key."""
        with transaction(self.database, self.identity) as db:
            if not self._change(db, ["reserved"], state="sent", busy_until=func.now() + BUSY):
                raise in_progress()

    def finish(self, db: Session) -> None:
        """Belongs in the transaction that saves the answer, so that both exist or neither."""
        if not self._change(db, ["reserved", "sent"], state="finished"):
            raise in_progress()

    def discard(self) -> None:
        with transaction(self.database, self.identity) as db:
            self._change(db, ["reserved", "sent"], state="discarded")

    def release(self) -> None:
        """This worker has stopped. A repeat need not wait until busy_until."""
        try:
            with transaction(self.database, self.identity) as db:
                self._change(db, ["reserved", "sent"], busy_until=func.now())
        except Exception:
            # The time limit has the same effect later. Keep the original error.
            logger.exception("a reservation could not be released")

    def _change(self, db: Session, before: list[str], **values: object) -> bool:
        changed = db.scalar(
            update(AnswerRequest)
            .where(
                AnswerRequest.org_id == self.identity.org_id,
                AnswerRequest.asked_by == self.identity.user_id,
                AnswerRequest.key_hash == self.key_hash,
                AnswerRequest.attempt == self.attempt,
                AnswerRequest.state.in_(before),
            )
            .values(**values)
            .returning(AnswerRequest.attempt)
        )
        return changed is not None


def transaction(database: Database, identity: Identity) -> AbstractContextManager[Session]:
    return database.transaction(
        org_id=identity.org_id, user_id=identity.user_id, role=identity.role
    )


def reserve(
    database: Database, identity: Identity, key: str | None, payload: list[str | None]
) -> Reservation:
    """Return a reservation that may start, or a finished one. Raise for everything else."""
    # The route requires a key if a provider is configured. Without one, no repeat can be
    # recognised, but then no model is asked either.
    key = key or secrets.token_hex(16)
    key_hash = _hash([key])
    # The key makes it impossible to find a short question by trying many hashes.
    payload_hash = _hash([key, *payload])
    answer_id = record_id("ans", identity, key)
    with transaction(database, identity) as db:
        # A repeat that arrives at the same moment waits here until the first one is stored.
        new = db.scalar(
            insert(AnswerRequest)
            .values(
                org_id=identity.org_id,
                asked_by=identity.user_id,
                key_hash=key_hash,
                payload_hash=payload_hash,
                answer_id=answer_id,
                busy_until=func.now() + BUSY,
            )
            .on_conflict_do_nothing()
            .returning(AnswerRequest.attempt)
        )
        if new is not None:
            return Reservation(database, identity, key_hash, answer_id, new)
        row, busy = db.execute(
            select(AnswerRequest, AnswerRequest.busy_until > func.clock_timestamp())
            .where(
                AnswerRequest.org_id == identity.org_id,
                AnswerRequest.asked_by == identity.user_id,
                AnswerRequest.key_hash == key_hash,
            )
            .with_for_update()
        ).one()
        if row.payload_hash != payload_hash:
            raise key_reused()
        if row.state == "finished":
            return Reservation(database, identity, key_hash, row.answer_id, row.attempt, True)
        if row.state == "discarded":
            raise access_changed()
        if busy:
            raise in_progress()
        if row.state == "sent":
            logger.warning(
                "an answer request has an unknown outcome",
                extra={"fields": {"answer_id": row.answer_id}},
            )
            raise outcome_unknown()
        row.attempt += 1
        row.busy_until = func.now() + BUSY
        return Reservation(database, identity, key_hash, row.answer_id, row.attempt)


@dataclass(frozen=True)
class ReservedGenerator:
    """Stores "sent" before every call, so no code path can reach the model without it."""

    generator: Generator
    reservation: Reservation

    @property
    def provider(self) -> str:
        return self.generator.provider

    @property
    def model(self) -> str:
        return self.generator.model

    def generate(self, prompt: Prompt) -> Generation:
        self.reservation.mark_sent()
        return self.generator.generate(prompt)


def _hash(values: list[str | None]) -> str:
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()

"""Makes it safe to receive the same request twice.

A browser can send a POST again by itself if the connection breaks before the response, even
if the first one was already processed. The web application therefore sends one key for each
submission. The key decides the ID of the new record, so a repeat finds the first record.
"""

import hashlib
import secrets
from typing import Annotated

from fastapi import Header
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from resolveops_api.auth import Identity
from resolveops_api.errors import ApiError

IdempotencyKey = Annotated[
    str | None,
    Header(
        pattern=r"^[A-Za-z0-9-]{16,64}$",
        description="One value for each submission. A repeat returns the first record.",
    ),
]


def record_id(prefix: str, identity: Identity, key: str | None) -> str:
    """The same user and key give the same ID. Without a key, every ID is new."""
    if key is None:
        return f"{prefix}_{secrets.token_hex(12)}"
    owner = f"{prefix}:{identity.org_id}:{identity.user_id}:{key}"
    return f"{prefix}_{hashlib.sha256(owner.encode()).hexdigest()[:24]}"


def lock_record(db: Session, new_id: str) -> None:
    """A repeat that arrives at the same moment waits until the first one is stored."""
    db.execute(select(func.pg_advisory_xact_lock(func.hashtext(new_id))))


def key_required() -> ApiError:
    return ApiError(400, "key_required", "Send an Idempotency-Key header with this request.")


def key_reused() -> ApiError:
    return ApiError(409, "key_reused", "This key was already used for a different request.")

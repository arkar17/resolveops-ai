import secrets
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from resolveops_api.auth import Identity
from resolveops_api.models import AuditEvent


def record_event(
    db: Session,
    identity: Identity,
    event_type: str,
    *,
    target_type: str,
    target_id: str,
    case_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Add an audit event to the caller's transaction, so both commit or neither does."""
    db.add(
        AuditEvent(
            event_id=f"aud_{secrets.token_hex(16)}",
            org_id=identity.org_id,
            occurred_at=datetime.now(UTC),
            actor_type="user",
            actor_id=identity.user_id,
            actor_role=identity.role.value,
            event_type=event_type,
            case_id=case_id,
            target_type=target_type,
            target_id=target_id,
            request_id=identity.request_id,
            details=details or {},
        )
    )


def record_system_event(
    db: Session,
    org_id: str,
    event_type: str,
    *,
    actor_id: str,
    target_type: str,
    target_id: str,
    case_id: str,
) -> None:
    """For a change that no person made, such as an expiry."""
    db.add(
        AuditEvent(
            event_id=f"aud_{secrets.token_hex(16)}",
            org_id=org_id,
            occurred_at=datetime.now(UTC),
            actor_type="system",
            actor_id=actor_id,
            event_type=event_type,
            case_id=case_id,
            target_type=target_type,
            target_id=target_id,
            details={},
        )
    )

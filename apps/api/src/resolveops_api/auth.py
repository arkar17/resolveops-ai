"""Who is asking, and what may they do?

Identity always comes from the session cookie and the database. Nothing here reads a
role or organization from the request.
"""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from resolveops_api.config import Settings
from resolveops_api.db import Database, set_local
from resolveops_api.errors import ApiError
from resolveops_api.models import Membership, Organization, User, UserSession
from resolveops_api.permissions import ROLE_PERMISSIONS, Permission, Role

SESSION_COOKIE = "resolveops_session"
DEVELOPMENT = "development"


@dataclass(frozen=True)
class Identity:
    user_id: str
    display_name: str
    org_id: str
    org_name: str
    timezone: str
    role: Role
    request_id: str

    @property
    def permissions(self) -> frozenset[Permission]:
        return ROLE_PERMISSIONS[self.role]


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_database(request: Request) -> Database:
    database: Database = request.app.state.database
    return database


def hash_token(token: str) -> str:
    """Only the hash is stored, so a database reader cannot reuse a session."""
    return hashlib.sha256(token.encode()).hexdigest()


def load_identity(db: Session, user_id: str, request_id: str) -> Identity | None:
    set_local(db, "app.user_id", user_id)
    membership = db.scalar(select(Membership).where(Membership.user_id == user_id))
    if membership is None:
        return None
    set_local(db, "app.org_id", membership.org_id)
    user = db.scalars(select(User).where(User.user_id == user_id)).one()
    organization = db.scalars(
        select(Organization).where(Organization.org_id == membership.org_id)
    ).one()
    return Identity(
        user_id=user.user_id,
        display_name=user.display_name,
        org_id=organization.org_id,
        org_name=organization.name,
        timezone=organization.timezone,
        role=Role(membership.role),
        request_id=request_id,
    )


def create_session(db: Session, user_id: str, ttl_hours: int) -> str:
    token = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    db.add(
        UserSession(
            token_hash=hash_token(token),
            user_id=user_id,
            auth_method=DEVELOPMENT,
            created_at=now,
            expires_at=now + timedelta(hours=ttl_hours),
        )
    )
    return token


def revoke_session(db: Session, token: str) -> None:
    db.execute(
        update(UserSession)
        .where(UserSession.token_hash == hash_token(token), UserSession.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )


def current_identity(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    database: Annotated[Database, Depends(get_database)],
) -> Identity:
    unauthenticated = ApiError(401, "not_authenticated", "Sign in to continue.")
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise unauthenticated
    with database.transaction() as db:
        session = db.scalar(
            select(UserSession).where(
                UserSession.token_hash == hash_token(token),
                UserSession.revoked_at.is_(None),
                UserSession.expires_at > datetime.now(UTC),
            )
        )
        if session is None:
            raise unauthenticated
        # Turning development sign-in off also ends the sessions it created.
        if session.auth_method == DEVELOPMENT and not settings.dev_auth_enabled:
            raise unauthenticated
        # The role is read on every request, so a role change applies immediately.
        identity = load_identity(db, session.user_id, request.state.request_id)
    if identity is None:
        raise unauthenticated
    return identity

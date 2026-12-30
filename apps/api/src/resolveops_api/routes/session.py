from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from resolveops_api.audit import record_event
from resolveops_api.auth import (
    SESSION_COOKIE,
    Identity,
    create_session,
    current_identity,
    get_database,
    get_settings,
    load_identity,
    revoke_session,
)
from resolveops_api.config import Settings
from resolveops_api.db import Database
from resolveops_api.errors import ApiError, error_responses
from resolveops_api.schemas import DevAccountOut, DevSignInIn, MeOut, OrganizationOut
from resolveops_api.seed_data import DEV_ACCOUNTS

router = APIRouter(prefix="/api", tags=["session"])
# Added to the application only when development sign-in is enabled.
dev_router = APIRouter(prefix="/api/dev-auth", tags=["development sign-in"])


def me_out(identity: Identity) -> MeOut:
    return MeOut(
        user_id=identity.user_id,
        display_name=identity.display_name,
        role=identity.role,
        organization=OrganizationOut(
            org_id=identity.org_id, name=identity.org_name, timezone=identity.timezone
        ),
        permissions=sorted(identity.permissions),
    )


@router.get("/me", responses=error_responses(401))
def me(identity: Annotated[Identity, Depends(current_identity)]) -> MeOut:
    return me_out(identity)


@router.post("/sign-out", status_code=204, responses=error_responses(401, 403))
def sign_out(
    request: Request,
    response: Response,
    identity: Annotated[Identity, Depends(current_identity)],
    database: Annotated[Database, Depends(get_database)],
) -> None:
    with database.transaction(org_id=identity.org_id) as db:
        revoke_session(db, request.cookies[SESSION_COOKIE])
        record_event(
            db, identity, "session.signed_out", target_type="user", target_id=identity.user_id
        )
    response.delete_cookie(SESSION_COOKIE, path="/")


@dev_router.get("/accounts")
def dev_accounts() -> list[DevAccountOut]:
    """Fictional accounts. Available only in development mode."""
    return [DevAccountOut.model_validate(a, from_attributes=True) for a in DEV_ACCOUNTS]


@dev_router.post("/sign-in", responses=error_responses(403, 404, 422))
def dev_sign_in(
    body: DevSignInIn,
    request: Request,
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
    database: Annotated[Database, Depends(get_database)],
) -> MeOut:
    """Sign in as a fictional user without a password. Development only."""
    unknown = ApiError(404, "unknown_account", "That development account does not exist.")
    if body.user_id not in {account.user_id for account in DEV_ACCOUNTS}:
        raise unknown
    with database.transaction() as db:
        identity = load_identity(db, body.user_id, request.state.request_id)
        if identity is None:
            raise unknown
        if old_token := request.cookies.get(SESSION_COOKIE):
            revoke_session(db, old_token)
        token = create_session(db, identity.user_id, settings.session_ttl_hours)
        record_event(
            db,
            identity,
            "session.signed_in",
            target_type="user",
            target_id=identity.user_id,
            details={"method": "development"},
        )
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=settings.session_ttl_hours * 3600,
        path="/",
        httponly=True,
        samesite="strict",
        secure=not settings.is_development,
    )
    return me_out(identity)

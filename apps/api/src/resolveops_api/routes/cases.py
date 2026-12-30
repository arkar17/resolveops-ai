import re
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import ColumnElement, and_, func, select
from sqlalchemy.orm import Session, aliased

from resolveops_api.audit import record_event
from resolveops_api.auth import Identity, get_database
from resolveops_api.authorization import require
from resolveops_api.db import Database
from resolveops_api.errors import ApiError, error_responses, not_found
from resolveops_api.models import AuditEvent, Case, User
from resolveops_api.permissions import Permission
from resolveops_api.records import LookupStatus, RecordTools, records_unavailable
from resolveops_api.repeats import IdempotencyKey, key_reused, lock_record, record_id
from resolveops_api.schemas import (
    AuditEventListOut,
    AuditEventOut,
    CaseCreateIn,
    CaseListOut,
    CaseOut,
)
from resolveops_api.tickets import settle_expired

router = APIRouter(prefix="/api", tags=["cases"])

Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=100_000)]
CASE_ID = re.compile(r"case_[a-z0-9_]{1,64}")


Creator = aliased(User)
Assignee = aliased(User)
Closer = aliased(User)
# System-created cases have no creator, so these are outer joins.
CASES = (
    select(Case, Creator.display_name, Assignee.display_name, Closer.display_name)
    .outerjoin(Creator, Creator.user_id == Case.created_by)
    .outerjoin(Assignee, Assignee.user_id == Case.assigned_to)
    .outerjoin(Closer, Closer.user_id == Case.closed_by)
)


def record_tools(request: Request, identity: Identity) -> RecordTools:
    """The organization comes from the session. No lookup accepts another one."""
    tools: RecordTools = request.app.state.record_tools(identity.org_id)
    return tools


def case_out(
    case: Case, creator_name: str | None, assignee_name: str | None, closer_name: str | None = None
) -> CaseOut:
    return CaseOut.model_validate(
        {
            **{c.key: getattr(case, c.key) for c in Case.__table__.columns},
            "created_by_name": creator_name,
            "assigned_to_name": assignee_name,
            "closed_by_name": closer_name,
        }
    )


def load_case(db: Session, org_id: str, case_id: str) -> CaseOut:
    row = None
    if CASE_ID.fullmatch(case_id):
        row = db.execute(CASES.where(Case.org_id == org_id, Case.case_id == case_id)).one_or_none()
    if row is None:
        raise not_found()
    return case_out(*row)


def list_events(
    db: Session, org_id: str, limit: int, offset: int, *where: ColumnElement[bool]
) -> AuditEventListOut:
    conditions = (AuditEvent.org_id == org_id, *where)
    rows = db.execute(
        select(AuditEvent, User.display_name)
        .outerjoin(User, and_(AuditEvent.actor_type == "user", User.user_id == AuditEvent.actor_id))
        .where(*conditions)
        .order_by(AuditEvent.occurred_at.desc(), AuditEvent.event_id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    total = db.scalar(select(func.count()).select_from(AuditEvent).where(*conditions)) or 0
    items = [
        AuditEventOut.model_validate(
            {
                **{c.key: getattr(event, c.key) for c in AuditEvent.__table__.columns},
                "actor_name": name,
            }
        )
        for event, name in rows
    ]
    return AuditEventListOut(items=items, total=total)


@router.get("/cases", responses=error_responses(401, 403, 422))
def list_cases(
    identity: Annotated[Identity, Depends(require(Permission.CASE_VIEW))],
    database: Annotated[Database, Depends(get_database)],
    limit: Limit = 50,
    offset: Offset = 0,
) -> CaseListOut:
    """List the cases in the signed-in user's organization, newest first."""
    in_org = Case.org_id == identity.org_id
    with database.transaction(org_id=identity.org_id) as db:
        settle_expired(db, identity.org_id)
        rows = db.execute(
            CASES.where(in_org)
            .order_by(Case.created_at.desc(), Case.case_id.desc())
            .limit(limit)
            .offset(offset)
        ).all()
        total = db.scalar(select(func.count()).select_from(Case).where(in_org)) or 0
    return CaseListOut(items=[case_out(*row) for row in rows], total=total)


@router.post("/cases", status_code=201, responses=error_responses(401, 403, 409, 422, 503))
def create_case(
    request: Request,
    body: CaseCreateIn,
    identity: Annotated[Identity, Depends(require(Permission.CASE_CREATE))],
    database: Annotated[Database, Depends(get_database)],
    idempotency_key: IdempotencyKey = None,
) -> CaseOut:
    """Open a case. The organization, creator and first assignee come from the session."""
    case = Case(
        case_id=record_id("case", identity, idempotency_key),
        org_id=identity.org_id,
        order_id=body.order_id,
        type="delivery_delay",
        status="open",
        customer_question=body.customer_question,
        created_by=identity.user_id,
        assigned_to=identity.user_id,
        created_at=datetime.now(UTC),
    )
    with database.transaction(org_id=identity.org_id) as db:
        lock_record(db, case.case_id)
        first = db.scalar(
            select(Case).where(Case.org_id == identity.org_id, Case.case_id == case.case_id)
        )
        if first is not None:
            if (first.order_id, first.customer_question) != (case.order_id, case.customer_question):
                raise key_reused()
            return load_case(db, identity.org_id, first.case_id)
        order = record_tools(request, identity).order(case.order_id)
        if order.failed:
            raise records_unavailable(order)
        if order.status == LookupStatus.NOT_FOUND:
            # The same answer for an order of another organization (ISO-4).
            raise ApiError(422, "order_not_found", "This order does not exist.")
        db.add(case)
        db.flush()
        record_event(
            db,
            identity,
            "case.created",
            target_type="case",
            target_id=case.case_id,
            case_id=case.case_id,
            details={"order_id": case.order_id, "assigned_to": case.assigned_to},
        )
    return case_out(case, identity.display_name, identity.display_name)


@router.get("/cases/{case_id}", responses=error_responses(401, 403, 404))
def get_case(
    case_id: str,
    identity: Annotated[Identity, Depends(require(Permission.CASE_VIEW))],
    database: Annotated[Database, Depends(get_database)],
) -> CaseOut:
    with database.transaction(org_id=identity.org_id) as db:
        settle_expired(db, identity.org_id)
        return load_case(db, identity.org_id, case_id)


@router.get(
    "/cases/{case_id}/audit-events", tags=["audit"], responses=error_responses(401, 403, 404, 422)
)
def list_case_events(
    case_id: str,
    identity: Annotated[Identity, Depends(require(Permission.AUDIT_VIEW_CASE))],
    database: Annotated[Database, Depends(get_database)],
    limit: Limit = 50,
    offset: Offset = 0,
) -> AuditEventListOut:
    with database.transaction(org_id=identity.org_id) as db:
        load_case(db, identity.org_id, case_id)
        return list_events(db, identity.org_id, limit, offset, AuditEvent.case_id == case_id)


@router.get("/audit-events", tags=["audit"], responses=error_responses(401, 403, 422))
def list_organization_events(
    identity: Annotated[Identity, Depends(require(Permission.AUDIT_VIEW_ORGANIZATION))],
    database: Annotated[Database, Depends(get_database)],
    limit: Limit = 50,
    offset: Offset = 0,
) -> AuditEventListOut:
    """The whole organization's audit trail. Admin only."""
    with database.transaction(org_id=identity.org_id) as db:
        return list_events(db, identity.org_id, limit, offset)

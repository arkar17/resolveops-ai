"""Tickets, closing tickets and cases, and the draft of a reply to the customer."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session, aliased

from resolveops_api.auth import Identity, get_database
from resolveops_api.authorization import require
from resolveops_api.db import Database
from resolveops_api.errors import ApiError, error_responses, not_found
from resolveops_api.models import CaseClosure, InvestigationRun, Ticket, User
from resolveops_api.permissions import Permission
from resolveops_api.records import records_unavailable
from resolveops_api.repeats import IdempotencyKey
from resolveops_api.replies import draft_reply
from resolveops_api.routes.cases import Limit, Offset, load_case, record_tools
from resolveops_api.schemas import (
    CaseClosureListOut,
    CaseClosureOut,
    CaseOut,
    CloseCaseIn,
    CloseTicketIn,
    ReopenCaseIn,
    ReplyDraftOut,
    TicketListOut,
    TicketOut,
)
from resolveops_api.tickets import (
    case_closed,
    close_case,
    close_ticket,
    facts_changed,
    latest_run,
    look,
    open_tickets,
    reopen_case,
)
from resolveops_api.workflow import Evidence

router = APIRouter(prefix="/api", tags=["tickets"])

Viewer = Annotated[Identity, Depends(require(Permission.CASE_VIEW))]
Db = Annotated[Database, Depends(get_database)]


def list_tickets(
    db: Session, org_id: str, limit: int, offset: int, *where: ColumnElement[bool]
) -> TicketListOut:
    conditions = (Ticket.org_id == org_id, *where)
    rows = db.execute(
        select(Ticket, User.display_name)
        .outerjoin(User, User.user_id == Ticket.closed_by)
        .where(*conditions)
        .order_by(Ticket.created_at.desc(), Ticket.ticket_id)
        .limit(limit)
        .offset(offset)
    ).all()
    total = db.scalar(select(func.count()).select_from(Ticket).where(*conditions)) or 0
    items = [
        TicketOut.model_validate(
            {
                **{c.key: getattr(ticket, c.key) for c in Ticket.__table__.columns},
                "closed_by_name": closer,
            }
        )
        for ticket, closer in rows
    ]
    return TicketListOut(items=items, total=total)


def load_ticket(db: Session, org_id: str, ticket_id: str) -> TicketOut:
    if "\x00" in ticket_id:
        raise not_found()
    found = list_tickets(db, org_id, 1, 0, Ticket.ticket_id == ticket_id).items
    if not found:
        raise not_found()
    return found[0]


@router.get("/cases/{case_id}/tickets", responses=error_responses(401, 403, 404, 422))
def list_case_tickets(
    case_id: str, identity: Viewer, database: Db, limit: Limit = 50, offset: Offset = 0
) -> TicketListOut:
    """The tickets of one case, also the closed ones, newest first."""
    with database.transaction(org_id=identity.org_id) as db:
        load_case(db, identity.org_id, case_id)
        return list_tickets(db, identity.org_id, limit, offset, Ticket.case_id == case_id)


@router.get("/tickets/{ticket_id}", responses=error_responses(401, 403, 404))
def get_ticket(ticket_id: str, identity: Viewer, database: Db) -> TicketOut:
    with database.transaction(org_id=identity.org_id) as db:
        return load_ticket(db, identity.org_id, ticket_id)


@router.post("/tickets/{ticket_id}/close", responses=error_responses(401, 403, 404, 409, 422))
def close_open_ticket(
    ticket_id: str,
    body: CloseTicketIn,
    identity: Annotated[Identity, Depends(require(Permission.TICKET_CLOSE))],
    database: Db,
) -> TicketOut:
    """Close a ticket for good. The same request again returns the same closed ticket."""
    with database.transaction(
        org_id=identity.org_id, user_id=identity.user_id, role=identity.role
    ) as db:
        load_ticket(db, identity.org_id, ticket_id)
        close_ticket(db, identity, ticket_id, body.outcome, body.reason)
        return load_ticket(db, identity.org_id, ticket_id)


@router.post("/cases/{case_id}/close", responses=error_responses(401, 403, 404, 409, 422))
def close_open_case(
    case_id: str,
    body: CloseCaseIn,
    identity: Annotated[Identity, Depends(require(Permission.CASE_CLOSE))],
    database: Db,
    idempotency_key: IdempotencyKey = None,
) -> CaseOut:
    """Close a case. It needs a case without an open ticket or a waiting proposal."""
    with database.transaction(
        org_id=identity.org_id, user_id=identity.user_id, role=identity.role
    ) as db:
        load_case(db, identity.org_id, case_id)
        close_case(db, identity, case_id, body.reason, idempotency_key)
        return load_case(db, identity.org_id, case_id)


@router.post("/cases/{case_id}/reopen", responses=error_responses(401, 403, 404, 409, 422))
def reopen_closed_case(
    case_id: str,
    body: ReopenCaseIn,
    identity: Annotated[Identity, Depends(require(Permission.CASE_REOPEN))],
    database: Db,
    idempotency_key: IdempotencyKey = None,
) -> CaseOut:
    """Open a closed case again. Its tickets stay closed, and a new one needs a new approval."""
    with database.transaction(
        org_id=identity.org_id, user_id=identity.user_id, role=identity.role
    ) as db:
        load_case(db, identity.org_id, case_id)
        reopen_case(db, identity, case_id, body.reason, idempotency_key)
        return load_case(db, identity.org_id, case_id)


@router.get("/cases/{case_id}/closures", responses=error_responses(401, 403, 404, 422))
def list_case_closures(
    case_id: str, identity: Viewer, database: Db, limit: Limit = 50, offset: Offset = 0
) -> CaseClosureListOut:
    """The earlier closures of a case that was reopened, newest first."""
    closer, reopener = aliased(User), aliased(User)
    conditions = (CaseClosure.org_id == identity.org_id, CaseClosure.case_id == case_id)
    with database.transaction(org_id=identity.org_id) as db:
        load_case(db, identity.org_id, case_id)
        rows = db.execute(
            select(CaseClosure, closer.display_name, reopener.display_name)
            .outerjoin(closer, closer.user_id == CaseClosure.closed_by)
            .outerjoin(reopener, reopener.user_id == CaseClosure.reopened_by)
            .where(*conditions)
            .order_by(CaseClosure.closed_at.desc())
            .limit(limit)
            .offset(offset)
        ).all()
        total = db.scalar(select(func.count()).select_from(CaseClosure).where(*conditions)) or 0
    items = [
        CaseClosureOut.model_validate(
            {
                **{c.key: getattr(row, c.key) for c in CaseClosure.__table__.columns},
                "closed_by_name": closed_by,
                "reopened_by_name": reopened_by,
            }
        )
        for row, closed_by, reopened_by in rows
    ]
    return CaseClosureListOut(items=items, total=total)


@router.get(
    "/cases/{case_id}/reply-draft",
    tags=["replies"],
    responses=error_responses(401, 403, 404, 409, 503),
)
def get_reply_draft(
    request: Request,
    case_id: str,
    identity: Annotated[Identity, Depends(require(Permission.REPLY_DRAFT))],
    database: Db,
) -> ReplyDraftOut:
    """Write a reply from the latest investigation, if the records still say the same."""
    now = datetime.now(UTC)
    with database.transaction(
        org_id=identity.org_id, user_id=identity.user_id, role=identity.role
    ) as db:
        case = load_case(db, identity.org_id, case_id)
        if case.status == "closed":
            raise case_closed()
        run = latest_run(db, identity.org_id, case_id)
        # "open" with an investigation means that the case was reopened after it.
        if run is None or case.status == "open":
            raise ApiError(409, "not_investigated", "Investigate this case first.")
        current = look(db, identity, record_tools(request, identity), case.order_id, now, "reply")
        if current.source_failed:
            raise records_unavailable(*current.lookups)
        if business_facts(run) != business_facts(current.explanation.evidence):
            raise facts_changed()
        reply = draft_reply(
            current.records,
            identity.timezone,
            now,
            ticket_open=bool(open_tickets(db, identity.org_id, case.order_id)),
        )
        if reply is None:
            raise ApiError(409, "no_verified_facts", "There is no order record to write about.")
        return ReplyDraftOut(run_id=run.run_id, text=reply.text, sources=reply.sources)


def business_facts(source: InvestigationRun | list[Evidence]) -> set[tuple[str, str, str]]:
    """The order, payment and delivery values, without policies and tickets.

    These may change without making a sentence of the reply wrong.
    """
    items = source if isinstance(source, list) else [Evidence(**e) for e in source.evidence]
    return {
        (e.source_id, e.field or "", e.content_hash)
        for e in items
        if e.kind == "business_record" and not e.source_id.startswith("ticket:")
    }

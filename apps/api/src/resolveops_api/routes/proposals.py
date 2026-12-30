from collections.abc import Callable
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy import ColumnElement, and_, func, select
from sqlalchemy.orm import Session, aliased

from resolveops_api.audit import record_event
from resolveops_api.auth import Identity, get_database, get_settings
from resolveops_api.authorization import require
from resolveops_api.config import Settings
from resolveops_api.db import Database
from resolveops_api.errors import ApiError, error_responses, not_found
from resolveops_api.models import InvestigationRun, Ticket, TicketProposal, User
from resolveops_api.permissions import Permission
from resolveops_api.repeats import IdempotencyKey
from resolveops_api.routes.cases import Limit, Offset, load_case, record_tools
from resolveops_api.routes.investigations import investigation_out
from resolveops_api.schemas import (
    ApproveIn,
    ProposalDetailOut,
    ProposalIn,
    ProposalListOut,
    ProposalOut,
    ProposalStatus,
    RejectIn,
)
from resolveops_api.tickets import (
    approve,
    propose,
    reject,
    settle_expired,
    withdraw_proposal,
)

router = APIRouter(prefix="/api", tags=["approvals"])

Viewer = Annotated[Identity, Depends(require(Permission.CASE_VIEW))]
Submitter = Annotated[Identity, Depends(require(Permission.PROPOSAL_SUBMIT))]
Decider = Annotated[Identity, Depends(require(Permission.PROPOSAL_DECIDE))]
Db = Annotated[Database, Depends(get_database)]

Proposer, Reviewer = aliased(User), aliased(User)
PROPOSALS = (
    select(TicketProposal, Proposer.display_name, Reviewer.display_name, Ticket.ticket_id)
    .outerjoin(Proposer, Proposer.user_id == TicketProposal.proposed_by)
    .outerjoin(Reviewer, Reviewer.user_id == TicketProposal.decided_by)
    .outerjoin(
        Ticket,
        and_(
            Ticket.org_id == TicketProposal.org_id,
            Ticket.proposal_id == TicketProposal.proposal_id,
        ),
    )
)


def list_proposals(
    db: Session, org_id: str, limit: int, offset: int, *where: ColumnElement[bool]
) -> ProposalListOut:
    conditions = (TicketProposal.org_id == org_id, *where)
    rows = db.execute(
        PROPOSALS.where(*conditions)
        .order_by(TicketProposal.proposed_at.desc(), TicketProposal.proposal_id)
        .limit(limit)
        .offset(offset)
    ).all()
    total = db.scalar(select(func.count()).select_from(TicketProposal).where(*conditions)) or 0
    items = [
        ProposalOut.model_validate(
            {
                **{c.key: getattr(proposal, c.key) for c in TicketProposal.__table__.columns},
                "proposed_by_name": proposer or proposal.proposed_by,
                "decided_by_name": reviewer,
                "ticket_id": ticket,
            }
        )
        for proposal, proposer, reviewer, ticket in rows
    ]
    return ProposalListOut(items=items, total=total)


def load_proposal(db: Session, org_id: str, proposal_id: str) -> ProposalDetailOut:
    if "\x00" in proposal_id:
        raise not_found()
    listed = list_proposals(db, org_id, 1, 0, TicketProposal.proposal_id == proposal_id).items
    if not listed:
        raise not_found()
    run = db.get_one(InvestigationRun, (org_id, listed[0].run_id))
    return ProposalDetailOut(**listed[0].model_dump(), investigation=investigation_out(run))


def change(
    database: Database,
    identity: Identity,
    proposal_id: str,
    action: Callable[[Session], TicketProposal | ApiError],
) -> ProposalDetailOut:
    """Run one change. An error that it returns is raised only after its changes are saved."""
    try:
        with database.transaction(
            org_id=identity.org_id, user_id=identity.user_id, role=identity.role
        ) as db:
            load_proposal(db, identity.org_id, proposal_id)
            result = action(db)
            if not isinstance(result, ApiError):
                return load_proposal(db, identity.org_id, proposal_id)
    except ApiError as error:
        if error.status == 403:
            with database.transaction(org_id=identity.org_id) as db:
                record_event(
                    db,
                    identity,
                    "access.denied",
                    target_type="proposal",
                    target_id=proposal_id,
                    details={"code": error.code},
                )
        raise
    raise result


@router.post(
    "/cases/{case_id}/proposals",
    status_code=201,
    responses=error_responses(401, 403, 404, 409, 422, 503),
)
def submit_proposal(
    request: Request,
    case_id: str,
    body: ProposalIn,
    identity: Submitter,
    database: Db,
    settings: Annotated[Settings, Depends(get_settings)],
    idempotency_key: IdempotencyKey = None,
) -> ProposalDetailOut:
    """Propose the ticket that the latest investigation permits. The content is then frozen."""
    ttl = timedelta(hours=settings.proposal_ttl_hours)
    with database.transaction(
        org_id=identity.org_id, user_id=identity.user_id, role=identity.role
    ) as db:
        load_case(db, identity.org_id, case_id)
        tools = record_tools(request, identity)
        proposal = propose(
            db, identity, tools, case_id, body.run_id, body.summary, idempotency_key, ttl
        )
        return load_proposal(db, identity.org_id, proposal.proposal_id)


@router.get("/cases/{case_id}/proposals", responses=error_responses(401, 403, 404, 422))
def list_case_proposals(
    case_id: str, identity: Viewer, database: Db, limit: Limit = 50, offset: Offset = 0
) -> ProposalListOut:
    with database.transaction(org_id=identity.org_id) as db:
        load_case(db, identity.org_id, case_id)
        settle_expired(db, identity.org_id)
        return list_proposals(db, identity.org_id, limit, offset, TicketProposal.case_id == case_id)


@router.get("/proposals", responses=error_responses(401, 403, 422))
def list_all_proposals(
    identity: Viewer,
    database: Db,
    status: ProposalStatus | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> ProposalListOut:
    """The proposals of the organization, newest first."""
    where = () if status is None else (TicketProposal.status == status,)
    with database.transaction(org_id=identity.org_id) as db:
        settle_expired(db, identity.org_id)
        return list_proposals(db, identity.org_id, limit, offset, *where)


@router.get("/proposals/{proposal_id}", responses=error_responses(401, 403, 404))
def get_proposal(proposal_id: str, identity: Viewer, database: Db) -> ProposalDetailOut:
    with database.transaction(org_id=identity.org_id) as db:
        settle_expired(db, identity.org_id)
        return load_proposal(db, identity.org_id, proposal_id)


@router.post(
    "/proposals/{proposal_id}/approve", responses=error_responses(401, 403, 404, 409, 422, 503)
)
def approve_proposal(
    request: Request, proposal_id: str, body: ApproveIn, identity: Decider, database: Db
) -> ProposalDetailOut:
    """Check the facts again, approve, and create the ticket. Repeating it changes nothing."""

    def action(db: Session) -> TicketProposal | ApiError:
        tools = record_tools(request, identity)
        return approve(db, identity, tools, proposal_id, body.payload_hash)

    return change(database, identity, proposal_id, action)


@router.post("/proposals/{proposal_id}/reject", responses=error_responses(401, 403, 404, 409, 422))
def reject_proposal(
    proposal_id: str, body: RejectIn, identity: Decider, database: Db
) -> ProposalDetailOut:
    return change(
        database,
        identity,
        proposal_id,
        lambda db: reject(db, identity, proposal_id, body.payload_hash, body.reason),
    )


@router.post("/proposals/{proposal_id}/withdraw", responses=error_responses(401, 403, 404, 409))
def withdraw_own_proposal(proposal_id: str, identity: Submitter, database: Db) -> ProposalDetailOut:
    return change(
        database, identity, proposal_id, lambda db: withdraw_proposal(db, identity, proposal_id)
    )

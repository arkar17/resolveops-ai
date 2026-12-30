"""Investigations, proposals, decisions and tickets, stored in PostgreSQL.

Every change to a case first locks the case, so changes to one case wait for each other. A decision
also locks the order and ticket type, because two cases can concern the same order.

A decision, its ticket, the case status and the audit events are one transaction. So an approval
without its ticket, or a ticket without its approval, cannot exist, also after a crash. This works
only because the fictional ticket system is a table here. A separate system needs the executor of
docs/architecture.md, section 8.

A function returns an ApiError, instead of raising it, when its changes must still be saved.
"""

import hashlib
import logging
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from resolveops_api.audit import record_event, record_system_event
from resolveops_api.auth import Identity
from resolveops_api.eligibility import InvestigationType, Result
from resolveops_api.errors import ApiError, not_found
from resolveops_api.models import (
    Case,
    CaseClosure,
    InvestigationRun,
    Membership,
    Ticket,
    TicketProposal,
)
from resolveops_api.observability import INVESTIGATIONS, fields, timed
from resolveops_api.permissions import ROLE_PERMISSIONS, Permission, Role
from resolveops_api.policy_rules import load_policies
from resolveops_api.records import RecordTools, records_unavailable
from resolveops_api.repeats import key_reused, record_id
from resolveops_api.workflow import ClosedTicket, Investigation, Request, digest, investigate

logger = logging.getLogger("resolveops.investigation")

CAN_INVESTIGATE = frozenset({"open", "investigated", "investigation_failed"})
# No proposal is waiting. An open ticket is a separate question, see case_ticket.
CAN_CLOSE = CAN_INVESTIGATE | {"action_completed"}


def lock_case(db: Session, org_id: str, case_id: str) -> Case:
    case = db.scalar(
        select(Case)
        .where(Case.org_id == org_id, Case.case_id == case_id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    if case is None:
        raise not_found()
    return case


def open_tickets(db: Session, org_id: str, order_id: str) -> dict[InvestigationType, str]:
    rows = db.execute(
        select(Ticket.investigation_type, Ticket.ticket_id).where(
            Ticket.org_id == org_id, Ticket.order_id == order_id, Ticket.status == "open"
        )
    )
    return {InvestigationType(kind): ticket_id for kind, ticket_id in rows}


def closed_tickets(db: Session, org_id: str, order_id: str) -> list[ClosedTicket]:
    rows = db.execute(
        select(Ticket.ticket_id, Ticket.investigation_type, Ticket.close_outcome, Ticket.closed_at)
        .where(Ticket.org_id == org_id, Ticket.order_id == order_id, Ticket.status == "closed")
        .order_by(Ticket.closed_at, Ticket.ticket_id)
    )
    return [
        ClosedTicket(ticket_id, InvestigationType(kind), outcome or "", closed_at)
        for ticket_id, kind, outcome, closed_at in rows
        if closed_at is not None
    ]


def case_ticket(db: Session, case: Case) -> str | None:
    """The open ticket of this case, if there is one."""
    return db.scalar(
        select(Ticket.ticket_id)
        .where(
            Ticket.org_id == case.org_id, Ticket.case_id == case.case_id, Ticket.status == "open"
        )
        .limit(1)
    )


def lock_work(db: Session, org_id: str, order_id: str, kind: str) -> None:
    """Creating and closing a ticket for the same order and type wait for each other."""
    work = f"ticket:{org_id}/{order_id}/{kind}"
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(work, 0))))


def check_role(db: Session, identity: Identity, permission: Permission) -> None:
    """Again after a lock, because the role was read before a wait that can take a moment."""
    role = db.scalar(
        select(Membership.role)
        .where(Membership.org_id == identity.org_id, Membership.user_id == identity.user_id)
        .execution_options(populate_existing=True)
    )
    if role is None or permission not in ROLE_PERMISSIONS[Role(role)]:
        raise ApiError(403, "permission_denied", "Your role does not allow this.")


Purpose = Literal["investigate", "propose", "approve", "reply"]


def look(
    db: Session,
    identity: Identity,
    tools: RecordTools,
    order_id: str,
    now: datetime,
    purpose: Purpose,
) -> Investigation:
    """Read everything again and decide again. Used to investigate, to propose and to approve.

    The time is for reading and deciding. It does not include waiting for the case, or saving.
    """
    result = None
    with timed() as timer:
        try:
            result = investigate(
                Request(identity.org_id, order_id, identity.timezone, now),
                tools,
                load_policies(db, identity.org_id, identity.role, now),
                open_tickets(db, identity.org_id, order_id),
                closed_tickets(db, identity.org_id, order_id),
            )
        finally:
            found = result.eligibility if result else None
            INVESTIGATIONS.labels(purpose, found.result if found else "error").observe(
                timer.seconds
            )
            logger.info(
                "investigation",
                extra=fields(
                    purpose=purpose,
                    result=found.result.value if found else "error",
                    reason=found and found.reason,
                    records_ms=result and result.records_ms,
                    duration_ms=timer.ms,
                ),
            )
    return result


def latest_run(db: Session, org_id: str, case_id: str) -> InvestigationRun | None:
    return db.scalar(
        select(InvestigationRun)
        .where(InvestigationRun.org_id == org_id, InvestigationRun.case_id == case_id)
        .order_by(InvestigationRun.as_of.desc(), InvestigationRun.run_id.desc())
        .limit(1)
    )


def run_investigation(
    db: Session, identity: Identity, tools: RecordTools, case_id: str, key: str | None
) -> InvestigationRun:
    case = lock_case(db, identity.org_id, case_id)
    settle_expired(db, identity.org_id, case_id)
    run_id = record_id("run", identity, key)
    first = db.get(InvestigationRun, (identity.org_id, run_id))
    if first is not None:
        if first.case_id != case_id:
            raise key_reused()
        return first
    if case.status == "closed":
        raise case_closed()
    # After its ticket is closed, a case can be investigated again.
    finished = case.status == "action_completed" and case_ticket(db, case) is None
    if case.status not in CAN_INVESTIGATE and not finished:
        raise ApiError(
            409,
            "case_not_ready",
            "This case cannot be investigated now, because a proposal is waiting or a ticket "
            "is open.",
        )
    now = datetime.now(UTC)
    result = look(db, identity, tools, case.order_id, now, "investigate")
    eligibility, explanation = result.eligibility, result.explanation
    run = InvestigationRun(
        org_id=identity.org_id,
        run_id=run_id,
        case_id=case_id,
        order_id=case.order_id,
        as_of=now,
        started_by=identity.user_id,
        outcome=explanation.outcome,
        result=eligibility.result,
        reason=eligibility.reason,
        investigation_type=eligibility.investigation_type,
        business_days_late=eligibility.business_days_late,
        conditions=[{"text": c.text, "met": c.met} for c in eligibility.conditions],
        policy_versions=result.policy_versions,
        findings=[f.model_dump(mode="json") for f in explanation.findings],
        gaps=[g.model_dump(mode="json") for g in explanation.gaps],
        evidence=[e.model_dump(mode="json") for e in explanation.evidence],
        draft_summary=explanation.draft_summary,
        facts_hash=result.facts_hash,
    )
    db.add(run)
    case.status = "investigated"
    db.flush()
    record_event(
        db,
        identity,
        "investigation.completed",
        target_type="investigation",
        target_id=run_id,
        case_id=case_id,
        details={
            "outcome": run.outcome,
            "result": run.result,
            "reason": run.reason,
            "policy_versions": run.policy_versions,
        },
    )
    return run


def case_closed() -> ApiError:
    return ApiError(409, "case_closed", "This case is closed.")


def payload_hash(proposal: TicketProposal) -> str:
    return digest(
        {
            "order_id": proposal.order_id,
            "investigation_type": proposal.investigation_type,
            "summary": proposal.summary,
            "run_id": proposal.run_id,
        }
    )


def facts_changed() -> ApiError:
    return ApiError(
        409,
        "facts_changed",
        "The records, policies or open tickets changed. A new investigation is needed.",
    )


def propose(
    db: Session,
    identity: Identity,
    tools: RecordTools,
    case_id: str,
    run_id: str,
    summary: str,
    key: str | None,
    ttl: timedelta,
) -> TicketProposal:
    case = lock_case(db, identity.org_id, case_id)
    settle_expired(db, identity.org_id, case_id)
    proposal_id = record_id("prop", identity, key)
    first = db.get(TicketProposal, (identity.org_id, proposal_id))
    if first is not None:
        if (first.case_id, first.run_id, first.summary) != (case_id, run_id, summary):
            raise key_reused()
        return first
    if case.status != "investigated":
        raise ApiError(
            409, "case_not_ready", "A ticket can only be proposed after an investigation."
        )
    run = latest_run(db, identity.org_id, case_id)
    if run is None or run.run_id != run_id or _used_up(db, run):
        raise ApiError(
            409, "investigation_outdated", "This investigation is out of date. Run a new one."
        )
    if run.result != Result.ELIGIBLE or run.investigation_type is None:
        raise ApiError(409, "not_eligible", "The policies do not permit a ticket for this order.")
    now = datetime.now(UTC)
    current = look(db, identity, tools, run.order_id, now, "propose")
    if current.source_failed:
        raise records_unavailable(*current.lookups)
    if not _same_facts(current, run.facts_hash, run.investigation_type):
        raise facts_changed()
    proposal = TicketProposal(
        org_id=identity.org_id,
        proposal_id=proposal_id,
        case_id=case_id,
        run_id=run_id,
        order_id=run.order_id,
        investigation_type=run.investigation_type,
        summary=summary,
        facts_hash=run.facts_hash,
        status="pending",
        proposed_by=identity.user_id,
        proposed_at=now,
        expires_at=now + ttl,
    )
    proposal.payload_hash = payload_hash(proposal)
    db.add(proposal)
    case.status = "awaiting_approval"
    db.flush()
    record_event(
        db,
        identity,
        "approval.requested",
        target_type="proposal",
        target_id=proposal_id,
        case_id=case_id,
        details={
            "run_id": run_id,
            "investigation_type": proposal.investigation_type,
            "payload_hash": proposal.payload_hash,
            "expires_at": proposal.expires_at.isoformat(),
        },
    )
    return proposal


def _used_up(db: Session, run: InvestigationRun) -> bool:
    """After an expired or invalidated proposal, its evidence may be out of date (APR-1)."""
    return bool(
        db.scalar(
            select(
                select(TicketProposal.proposal_id)
                .where(
                    TicketProposal.org_id == run.org_id,
                    TicketProposal.run_id == run.run_id,
                    TicketProposal.status.in_(["expired", "invalidated"]),
                )
                .exists()
            )
        )
    )


def _same_facts(current: Investigation, facts: str, kind: str) -> bool:
    eligibility = current.eligibility
    return (
        current.facts_hash == facts
        and eligibility.result == Result.ELIGIBLE
        and eligibility.investigation_type == kind
    )


def lock_proposal(db: Session, org_id: str, proposal_id: str) -> tuple[Case, TicketProposal]:
    """Lock its case, and only then read the proposal."""
    case_id = db.scalar(
        select(TicketProposal.case_id).where(
            TicketProposal.org_id == org_id, TicketProposal.proposal_id == proposal_id
        )
    )
    if case_id is None:
        raise not_found()
    case = lock_case(db, org_id, case_id)
    proposal = db.get_one(TicketProposal, (org_id, proposal_id), populate_existing=True)
    return case, proposal


def own_proposal() -> ApiError:
    return ApiError(403, "own_proposal", "You cannot decide about your own proposal.")


def _ready_to_decide(
    db: Session, identity: Identity, proposal_id: str, content: str
) -> tuple[Case, TicketProposal, ApiError | None]:
    """The checks that approving and rejecting share. The last value must be saved, not raised."""
    case, proposal = lock_proposal(db, identity.org_id, proposal_id)
    # IDs, not roles: a proposer who became a reviewer is still the proposer (APR-10).
    if proposal.proposed_by == identity.user_id:
        raise own_proposal()
    check_role(db, identity, Permission.PROPOSAL_DECIDE)
    if content != proposal.payload_hash or payload_hash(proposal) != proposal.payload_hash:
        raise ApiError(409, "content_changed", "This is not the content that you reviewed.")
    if settle_expired(db, identity.org_id, case.case_id) or proposal.status == "expired":
        error = ApiError(
            409, "proposal_expired", "This proposal has expired. A new investigation is needed."
        )
        return case, proposal, error
    return case, proposal, None


def already_decided() -> ApiError:
    return ApiError(409, "already_decided", "This proposal is no longer waiting for a decision.")


def approve(
    db: Session, identity: Identity, tools: RecordTools, proposal_id: str, content: str
) -> TicketProposal | ApiError:
    """Check everything again, then approve and create the ticket in the same transaction."""
    case, proposal, expired = _ready_to_decide(db, identity, proposal_id, content)
    if expired is not None:
        return expired
    if proposal.status == "approved" and proposal.decided_by == identity.user_id:
        return proposal  # The same request again. The ticket exists already.
    if proposal.status != "pending":
        raise already_decided()

    lock_work(db, proposal.org_id, proposal.order_id, proposal.investigation_type)
    kind = InvestigationType(proposal.investigation_type)
    existing = open_tickets(db, identity.org_id, proposal.order_id).get(kind)
    if existing is not None:
        _invalidate(db, identity, case, proposal, "open_ticket_exists", {"ticket_id": existing})
        return ApiError(
            409, "open_ticket_exists", f"Ticket {existing} is already open for this order."
        )
    now = datetime.now(UTC)
    if now >= proposal.expires_at:  # It can expire while this request waits for a lock.
        settle_expired(db, identity.org_id, case.case_id)
        return ApiError(409, "proposal_expired", "This proposal has expired.")
    current = look(db, identity, tools, proposal.order_id, now, "approve")
    if current.source_failed:
        raise records_unavailable(
            *current.lookups
        )  # Nothing is known to have changed, so it stays pending.
    if not _same_facts(current, proposal.facts_hash, kind):
        _invalidate(db, identity, case, proposal, "facts_changed", {})
        return facts_changed()

    proposal.status, proposal.decided_by, proposal.decided_at = "approved", identity.user_id, now
    db.flush()  # The database accepts a ticket only for an approved proposal.
    ticket = Ticket(
        org_id=proposal.org_id,
        ticket_id=ticket_id(proposal),
        proposal_id=proposal.proposal_id,
        proposal_status="approved",
        case_id=proposal.case_id,
        order_id=proposal.order_id,
        investigation_type=proposal.investigation_type,
        summary=proposal.summary,
        status="open",
        created_at=now,
    )
    db.add(ticket)
    case.status = "action_completed"
    db.flush()
    record_event(
        db,
        identity,
        "approval.approved",
        target_type="proposal",
        target_id=proposal.proposal_id,
        case_id=case.case_id,
        details={"payload_hash": proposal.payload_hash},
    )
    record_event(
        db,
        identity,
        "ticket.created",
        target_type="ticket",
        target_id=ticket.ticket_id,
        case_id=case.case_id,
        details={
            "proposal_id": proposal.proposal_id,
            "investigation_type": ticket.investigation_type,
        },
    )
    return proposal


def ticket_id(proposal: TicketProposal) -> str:
    owner = f"ticket:{proposal.org_id}:{proposal.proposal_id}"
    return f"tkt_{hashlib.sha256(owner.encode()).hexdigest()[:24]}"


def reject(
    db: Session, identity: Identity, proposal_id: str, content: str, reason: str
) -> TicketProposal | ApiError:
    case, proposal, expired = _ready_to_decide(db, identity, proposal_id, content)
    if expired is not None:
        return expired
    if (proposal.status, proposal.decided_by, proposal.decision_reason) == (
        "rejected",
        identity.user_id,
        reason,
    ):
        return proposal
    if proposal.status != "pending":
        raise already_decided()
    proposal.status, proposal.decided_by = "rejected", identity.user_id
    proposal.decided_at, proposal.decision_reason = datetime.now(UTC), reason
    case.status = "investigated"
    db.flush()
    record_event(
        db,
        identity,
        "approval.rejected",
        target_type="proposal",
        target_id=proposal_id,
        case_id=case.case_id,
    )
    return proposal


def withdraw_proposal(
    db: Session, identity: Identity, proposal_id: str
) -> TicketProposal | ApiError:
    case, proposal = lock_proposal(db, identity.org_id, proposal_id)
    if proposal.proposed_by != identity.user_id:
        raise ApiError(403, "not_your_proposal", "Only the person who proposed it can withdraw it.")
    if settle_expired(db, identity.org_id, case.case_id):
        return ApiError(409, "proposal_expired", "This proposal has already expired.")
    if proposal.status == "cancelled":
        return proposal
    if proposal.status != "pending":
        raise already_decided()
    proposal.status, proposal.decided_at = "cancelled", datetime.now(UTC)
    case.status = "investigated"
    db.flush()
    record_event(
        db,
        identity,
        "approval.cancelled",
        target_type="proposal",
        target_id=proposal_id,
        case_id=case.case_id,
    )
    return proposal


def close_ticket(
    db: Session, identity: Identity, ticket_id: str, outcome: str, reason: str
) -> Ticket:
    """Finish the work. The ticket, its approval and its history stay.

    The case keeps its status "action_completed". It is not "investigated" again, because a new
    ticket needs a new investigation, a new proposal and a new approval.
    """
    case_id = db.scalar(
        select(Ticket.case_id).where(
            Ticket.org_id == identity.org_id, Ticket.ticket_id == ticket_id
        )
    )
    if case_id is None:
        raise not_found()
    lock_case(db, identity.org_id, case_id)
    ticket = db.get_one(Ticket, (identity.org_id, ticket_id), populate_existing=True)
    lock_work(db, ticket.org_id, ticket.order_id, ticket.investigation_type)
    check_role(db, identity, Permission.TICKET_CLOSE)
    if ticket.status == "closed":
        if (ticket.closed_by, ticket.close_outcome, ticket.close_reason) == (
            identity.user_id,
            outcome,
            reason,
        ):
            return ticket  # The same request again.
        raise ApiError(409, "already_closed", "This ticket is already closed.")
    ticket.status, ticket.close_outcome, ticket.close_reason = "closed", outcome, reason
    ticket.closed_by, ticket.closed_at = identity.user_id, datetime.now(UTC)
    db.flush()
    record_event(
        db,
        identity,
        "ticket.closed",
        target_type="ticket",
        target_id=ticket_id,
        case_id=case_id,
        details={"outcome": outcome, "investigation_type": ticket.investigation_type},
    )
    return ticket


def same_closing(row: Case | CaseClosure, case_id: str, reason: str) -> bool:
    return (row.case_id, row.close_reason) == (case_id, reason)


def close_case(
    db: Session, identity: Identity, case_id: str, reason: str, key: str | None = None
) -> Case:
    """The locked case makes this wait for an approval of the same case, and the reverse.

    The key matters after a reopening: a late repeat of the first closing must not close the case
    a second time.
    """
    case = lock_case(db, identity.org_id, case_id)
    settle_expired(db, identity.org_id, case_id)
    check_role(db, identity, Permission.CASE_CLOSE)
    closing_id = record_id("closing", identity, key)
    earlier = db.scalar(
        select(CaseClosure).where(
            CaseClosure.org_id == identity.org_id, CaseClosure.closing_id == closing_id
        )
    )
    if earlier is not None:
        if not same_closing(earlier, case_id, reason):
            raise key_reused()
        return case  # As it is now, which may be open again.
    if case.status == "closed":
        if case.closed_by == identity.user_id and same_closing(case, case_id, reason):
            return case
        raise ApiError(409, "already_closed", "This case is already closed.")
    open_ticket = case_ticket(db, case)
    if open_ticket is not None:
        raise ApiError(409, "ticket_open", f"Close ticket {open_ticket} first.")
    if case.status not in CAN_CLOSE:
        raise ApiError(
            409,
            "proposal_waiting",
            "A ticket proposal is waiting for a decision. Withdraw it, or wait for the reviewer.",
        )
    before = case.status
    case.status, case.close_reason, case.closing_id = "closed", reason, closing_id
    case.closed_by, case.closed_at = identity.user_id, datetime.now(UTC)
    db.flush()
    record_event(
        db,
        identity,
        "case.closed",
        target_type="case",
        target_id=case_id,
        case_id=case_id,
        details={"previous_status": before},
    )
    return case


def reopen_case(
    db: Session, identity: Identity, case_id: str, reason: str, key: str | None
) -> Case:
    """Start again with status "open". So a new ticket needs a new investigation and approval.

    The closure moves to the history. The tickets of the case stay closed.
    """
    case = lock_case(db, identity.org_id, case_id)
    check_role(db, identity, Permission.CASE_REOPEN)
    reopening_id = record_id("reopening", identity, key)
    first = db.get(CaseClosure, (identity.org_id, reopening_id))
    if first is None and key is None and case.status != "closed":
        last = db.scalar(
            select(CaseClosure)
            .where(CaseClosure.org_id == identity.org_id, CaseClosure.case_id == case_id)
            .order_by(CaseClosure.closed_at.desc())
            .limit(1)
        )
        same = last is not None and (last.reopened_by, last.reopen_reason) == (
            identity.user_id,
            reason,
        )
        first = last if same else None
    if first is not None:
        if (first.case_id, first.reopen_reason) != (case_id, reason):
            raise key_reused()
        return case  # The same request again. The case is returned as it is now.
    if case.closed_by is None or case.close_reason is None or case.closed_at is None:
        raise ApiError(409, "not_closed", "This case is not closed.")
    before, now = case.closed_at, datetime.now(UTC)
    db.add(
        CaseClosure(
            org_id=identity.org_id,
            reopening_id=reopening_id,
            case_id=case_id,
            closing_id=case.closing_id,
            closed_by=case.closed_by,
            close_reason=case.close_reason,
            closed_at=before,
            reopened_by=identity.user_id,
            reopen_reason=reason,
            reopened_at=now,
        )
    )
    db.flush()  # The database accepts the change of the case only after this.
    case.status, case.closing_id = "open", None
    case.closed_by = case.close_reason = case.closed_at = None
    db.flush()
    record_event(
        db,
        identity,
        "case.reopened",
        target_type="case",
        target_id=case_id,
        case_id=case_id,
        details={"closed_at": before.isoformat()},
    )
    return case


def _invalidate(
    db: Session,
    identity: Identity,
    case: Case,
    proposal: TicketProposal,
    reason: str,
    details: dict[str, str],
) -> None:
    proposal.status, proposal.decided_at = "invalidated", datetime.now(UTC)
    proposal.decision_reason = reason
    case.status = "investigated"
    db.flush()
    record_event(
        db,
        identity,
        "approval.invalidated",
        target_type="proposal",
        target_id=proposal.proposal_id,
        case_id=case.case_id,
        details={"reason": reason, **details},
    )


def settle_expired(db: Session, org_id: str, case_id: str | None = None) -> int:
    """Record that proposals expired. No background job does it, so readers and writers do.

    Whether a proposal may be approved never depends on this: approving checks the time itself.
    """
    due = select(TicketProposal.case_id, TicketProposal.proposal_id).where(
        TicketProposal.org_id == org_id,
        TicketProposal.status == "pending",
        TicketProposal.expires_at <= func.clock_timestamp(),
    )
    if case_id is not None:
        due = due.where(TicketProposal.case_id == case_id)
    settled = 0
    # Always in the same order, so that two readers cannot wait for each other.
    for _, proposal_id in db.execute(due.order_by(TicketProposal.case_id)).all():
        case, proposal = lock_proposal(db, org_id, proposal_id)
        if proposal.status != "pending":
            continue
        proposal.status, proposal.decided_at = "expired", proposal.expires_at
        case.status = "investigated"
        db.flush()
        record_system_event(
            db,
            org_id,
            "approval.expired",
            actor_id="expiry",
            target_type="proposal",
            target_id=proposal_id,
            case_id=case.case_id,
        )
        settled += 1
    return settled

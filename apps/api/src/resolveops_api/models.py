from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, ExcludeConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    type_annotation_map = {
        str: Text,
        datetime: DateTime(timezone=True),
        date: Date(),
        dict[str, Any]: JSONB,
        list[Any]: JSONB,
    }


class Organization(Base):
    __tablename__ = "organizations"

    org_id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    timezone: Mapped[str]


class User(Base):
    __tablename__ = "users"

    user_id: Mapped[str] = mapped_column(primary_key=True)
    display_name: Mapped[str]


class Membership(Base):
    __tablename__ = "memberships"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_memberships_one_org_per_user"),
        CheckConstraint(
            "role IN ('admin', 'support_agent', 'reviewer')", name="ck_memberships_role"
        ),
    )

    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.org_id"), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.user_id"), primary_key=True)
    role: Mapped[str]


class UserSession(Base):
    __tablename__ = "sessions"

    token_hash: Mapped[str] = mapped_column(primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.user_id"))
    auth_method: Mapped[str]
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    revoked_at: Mapped[datetime | None]


class Case(Base):
    __tablename__ = "cases"
    __table_args__ = (
        UniqueConstraint("org_id", "case_id", name="uq_cases_org_case"),
        ForeignKeyConstraint(
            ["org_id", "created_by"],
            ["memberships.org_id", "memberships.user_id"],
            name="fk_cases_creator_membership",
        ),
        ForeignKeyConstraint(
            ["org_id", "assigned_to"],
            ["memberships.org_id", "memberships.user_id"],
            name="fk_cases_assignee_membership",
        ),
        CheckConstraint("type IN ('delivery_delay')", name="ck_cases_type"),
        CheckConstraint(
            "status IN ('open', 'investigating', 'investigation_failed', 'investigated', "
            "'awaiting_approval', 'executing', 'action_completed', 'closed')",
            name="ck_cases_status",
        ),
        ForeignKeyConstraint(
            ["org_id", "closed_by"],
            ["memberships.org_id", "memberships.user_id"],
            name="fk_cases_closed_by",
        ),
        CheckConstraint(
            "num_nonnulls(closed_by, close_reason, closed_at) ="
            " CASE WHEN status = 'closed' THEN 3 ELSE 0 END",
            name="ck_cases_closed",
        ),
        CheckConstraint("btrim(close_reason) <> ''", name="ck_cases_close_reason"),
        CheckConstraint("closing_id IS NULL OR status = 'closed'", name="ck_cases_closing_id"),
        Index("ix_cases_org_created", "org_id", "created_at", "case_id"),
    )

    case_id: Mapped[str] = mapped_column(primary_key=True)
    org_id: Mapped[str]
    order_id: Mapped[str]
    type: Mapped[str]
    status: Mapped[str]
    customer_question: Mapped[str]
    # No creator means that the system created the case, as the seed process does.
    created_by: Mapped[str | None]
    assigned_to: Mapped[str | None]
    created_at: Mapped[datetime]
    closed_by: Mapped[str | None]
    close_reason: Mapped[str | None]
    closed_at: Mapped[datetime | None]
    # The request that closed it, so that a repeat is recognised.
    closing_id: Mapped[str | None]


class CaseClosure(Base):
    """An earlier closure, and how it ended. Written when a case is reopened. Never changed."""

    __tablename__ = "case_closures"
    __table_args__ = (
        ForeignKeyConstraint(
            ["org_id", "case_id"], ["cases.org_id", "cases.case_id"], name="fk_case_closures_case"
        ),
        ForeignKeyConstraint(
            ["org_id", "closed_by"],
            ["memberships.org_id", "memberships.user_id"],
            name="fk_case_closures_closed_by",
        ),
        ForeignKeyConstraint(
            ["org_id", "reopened_by"],
            ["memberships.org_id", "memberships.user_id"],
            name="fk_case_closures_reopened_by",
        ),
        UniqueConstraint("org_id", "case_id", "closed_at", name="uq_case_closures_once"),
        CheckConstraint("btrim(reopen_reason) <> ''", name="ck_case_closures_reason"),
        CheckConstraint("reopened_at >= closed_at", name="ck_case_closures_order"),
    )

    org_id: Mapped[str] = mapped_column(primary_key=True)
    reopening_id: Mapped[str] = mapped_column(primary_key=True)
    case_id: Mapped[str]
    closing_id: Mapped[str | None]
    closed_by: Mapped[str]
    close_reason: Mapped[str]
    closed_at: Mapped[datetime]
    reopened_by: Mapped[str]
    reopen_reason: Mapped[str]
    reopened_at: Mapped[datetime]


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["org_id", "case_id"], ["cases.org_id", "cases.case_id"], name="fk_audit_events_case"
        ),
        CheckConstraint("actor_type IN ('user', 'system')", name="ck_audit_events_actor_type"),
        Index("ix_audit_events_org_occurred", "org_id", "occurred_at", "event_id"),
        Index("ix_audit_events_org_case", "org_id", "case_id", "occurred_at"),
    )

    event_id: Mapped[str] = mapped_column(primary_key=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.org_id"))
    occurred_at: Mapped[datetime]
    actor_type: Mapped[str]
    actor_id: Mapped[str]
    actor_role: Mapped[str | None]
    event_type: Mapped[str]
    case_id: Mapped[str | None]
    target_type: Mapped[str]
    target_id: Mapped[str]
    request_id: Mapped[str | None]
    details: Mapped[dict[str, Any]]


class PolicyDocument(Base):
    """The stable identity of a policy. Its text lives in versions."""

    __tablename__ = "policy_documents"
    __table_args__ = (
        CheckConstraint(
            "audience IN ('all_staff', 'reviewers', 'admins')", name="ck_policy_documents_audience"
        ),
    )

    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.org_id"), primary_key=True)
    policy_id: Mapped[str] = mapped_column(primary_key=True)
    audience: Mapped[str]
    created_at: Mapped[datetime]


class PolicyVersion(Base):
    __tablename__ = "policy_versions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["org_id", "policy_id"],
            ["policy_documents.org_id", "policy_documents.policy_id"],
            name="fk_policy_versions_document",
        ),
        ForeignKeyConstraint(
            ["org_id", "uploaded_by"],
            ["memberships.org_id", "memberships.user_id"],
            name="fk_policy_versions_uploader",
        ),
        CheckConstraint("version >= 1", name="ck_policy_versions_number"),
        CheckConstraint(
            "status IN ('draft', 'published', 'withdrawn')", name="ck_policy_versions_status"
        ),
        CheckConstraint("source_format IN ('markdown', 'text')", name="ck_policy_versions_format"),
        CheckConstraint(
            "ingestion_status IN ('ready', 'failed')", name="ck_policy_versions_ingestion"
        ),
        CheckConstraint(
            "status <> 'published' OR (ingestion_status = 'ready' AND published_at IS NOT NULL)",
            name="ck_policy_versions_published_ready",
        ),
        CheckConstraint("effective_to > effective_from", name="ck_policy_versions_dates"),
        Index(
            "uq_policy_versions_same_source",
            "org_id",
            "policy_id",
            "source_hash",
            "effective_from",
            unique=True,
            postgresql_where=text("status <> 'withdrawn'"),
        ),
    )

    org_id: Mapped[str] = mapped_column(primary_key=True)
    policy_id: Mapped[str] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str]
    status: Mapped[str]
    effective_from: Mapped[datetime]
    effective_to: Mapped[datetime | None]
    source_format: Mapped[str]
    source_text: Mapped[str]
    source_hash: Mapped[str]
    ingestion_status: Mapped[str]
    ingestion_message: Mapped[str | None]
    chunker: Mapped[str]
    uploaded_by: Mapped[str | None]
    uploaded_at: Mapped[datetime]
    published_at: Mapped[datetime | None]
    withdrawn_at: Mapped[datetime | None]
    # The values that code needs, see policy_rules.py. Set once, when the version is published.
    # Null means that nobody confirmed any.
    rule_parameters: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))


PolicyVersion.__table__.append_constraint(  # type: ignore[attr-defined]
    ExcludeConstraint(
        (PolicyVersion.org_id, "="),
        (PolicyVersion.policy_id, "="),
        (func.tstzrange(PolicyVersion.effective_from, PolicyVersion.effective_to), "&&"),
        name="ex_policy_versions_no_overlap",
        where=text("status = 'published'"),
    )
)


class PolicyIndexVersion(Base):
    """What the search index holds. Written only by the indexer."""

    __tablename__ = "policy_index_versions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["org_id", "policy_id", "version"],
            ["policy_versions.org_id", "policy_versions.policy_id", "policy_versions.version"],
            name="fk_policy_index_versions_version",
        ),
        CheckConstraint("status IN ('writing', 'ready')", name="ck_policy_index_versions_status"),
    )

    org_id: Mapped[str] = mapped_column(primary_key=True)
    policy_id: Mapped[str] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True)
    index_name: Mapped[str] = mapped_column(primary_key=True)
    status: Mapped[str]
    effective_from: Mapped[datetime]
    effective_to: Mapped[datetime | None]
    passages: Mapped[int]
    truncated_passages: Mapped[int]
    embedding_model: Mapped[str]
    dimensions: Mapped[int]
    chunker: Mapped[str]
    updated_at: Mapped[datetime]


class PolicyPassage(Base):
    __tablename__ = "policy_passages"
    __table_args__ = (
        ForeignKeyConstraint(
            ["org_id", "policy_id", "version"],
            ["policy_versions.org_id", "policy_versions.policy_id", "policy_versions.version"],
            name="fk_policy_passages_version",
        ),
        UniqueConstraint(
            "org_id", "policy_id", "version", "position", name="uq_policy_passages_position"
        ),
        CheckConstraint(
            "start_offset >= 0 AND end_offset - start_offset = char_length(text)",
            name="ck_policy_passages_offsets",
        ),
        Index("ix_policy_passages_search", "search_vector", postgresql_using="gin"),
    )

    org_id: Mapped[str] = mapped_column(primary_key=True)
    passage_id: Mapped[str] = mapped_column(primary_key=True)
    policy_id: Mapped[str]
    version: Mapped[int]
    position: Mapped[int]
    section: Mapped[str]
    heading: Mapped[str | None]
    text: Mapped[str]
    start_offset: Mapped[int]
    end_offset: Mapped[int]
    content_hash: Mapped[str]
    search_vector: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed(
            "setweight(to_tsvector('english', translate(coalesce(heading, ''), '<', ' ')), 'A')"
            " || setweight(to_tsvector('english', translate(text, '<', ' ')), 'B')",
            persisted=True,
        ),
        deferred=True,
    )


class AnswerRequest(Base):
    """The reservation of one submitted question. See answer_requests.py."""

    __tablename__ = "answer_requests"
    __table_args__ = (
        ForeignKeyConstraint(
            ["org_id", "asked_by"],
            ["memberships.org_id", "memberships.user_id"],
            name="fk_answer_requests_asked_by",
        ),
        UniqueConstraint("org_id", "answer_id", name="uq_answer_requests_answer"),
        CheckConstraint(
            "state IN ('reserved', 'sent', 'finished', 'discarded')",
            name="ck_answer_requests_state",
        ),
    )

    org_id: Mapped[str] = mapped_column(primary_key=True)
    asked_by: Mapped[str] = mapped_column(primary_key=True)
    key_hash: Mapped[str] = mapped_column(primary_key=True)
    payload_hash: Mapped[str]
    answer_id: Mapped[str]
    state: Mapped[str] = mapped_column(server_default="reserved")
    attempt: Mapped[int] = mapped_column(server_default="1")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    busy_until: Mapped[datetime]


class PolicyAnswer(Base):
    """One question and its checked result. The person who asked is the only reader."""

    __tablename__ = "policy_answers"
    __table_args__ = (
        ForeignKeyConstraint(
            ["org_id", "asked_by"],
            ["memberships.org_id", "memberships.user_id"],
            name="fk_policy_answers_asked_by",
        ),
        CheckConstraint(
            "outcome IN ('answered', 'partially_answered', 'insufficient_evidence',"
            " 'conflicting_evidence', 'generation_unavailable', 'invalid_generation',"
            " 'evidence_changed')",
            name="ck_policy_answers_outcome",
        ),
        CheckConstraint(
            "(failure_code IS NOT NULL) = (outcome IN ('generation_unavailable',"
            " 'invalid_generation', 'evidence_changed'))",
            name="ck_policy_answers_failure_code",
        ),
        CheckConstraint(
            "direct_answer IN ('yes', 'no')"
            " AND outcome IN ('answered', 'partially_answered') OR direct_answer IS NULL",
            name="ck_policy_answers_direct_answer",
        ),
        Index("ix_policy_answers_asked_by", "org_id", "asked_by", "asked_at"),
        Index("ix_policy_answers_expires_at", "expires_at"),
    )

    org_id: Mapped[str] = mapped_column(primary_key=True)
    answer_id: Mapped[str] = mapped_column(primary_key=True)
    asked_by: Mapped[str]
    asked_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    question: Mapped[str]
    outcome: Mapped[str]
    failure_code: Mapped[str | None]
    direct_answer: Mapped[str | None]
    claims: Mapped[list[Any]]
    limitations: Mapped[list[Any]]
    missing_information: Mapped[list[Any]]
    retrieval_method: Mapped[str]
    retrieval_configuration: Mapped[str]
    retrieval_ms: Mapped[int]
    provider: Mapped[str | None]
    model: Mapped[str | None]
    prompt_version: Mapped[str | None]
    provider_request_id: Mapped[str | None]
    generation_ms: Mapped[int | None]
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]


class PolicyAnswerEvidence(Base):
    """The passages that were supplied, in order. Passages never change, so no copy is needed."""

    __tablename__ = "policy_answer_evidence"
    __table_args__ = (
        ForeignKeyConstraint(
            ["org_id", "answer_id"],
            ["policy_answers.org_id", "policy_answers.answer_id"],
            name="fk_policy_answer_evidence_answer",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["org_id", "passage_id"],
            ["policy_passages.org_id", "policy_passages.passage_id"],
            name="fk_policy_answer_evidence_passage",
        ),
    )

    org_id: Mapped[str] = mapped_column(primary_key=True)
    answer_id: Mapped[str] = mapped_column(primary_key=True)
    position: Mapped[int] = mapped_column(primary_key=True)
    passage_id: Mapped[str]


class CompanyHoliday(Base):
    __tablename__ = "company_holidays"

    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.org_id"), primary_key=True)
    day: Mapped[date] = mapped_column(primary_key=True)


class InvestigationRun(Base):
    """One investigation with the evidence as it was at that time (D-011). Never changed."""

    __tablename__ = "investigations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["org_id", "case_id"], ["cases.org_id", "cases.case_id"], name="fk_investigations_case"
        ),
        ForeignKeyConstraint(
            ["org_id", "started_by"],
            ["memberships.org_id", "memberships.user_id"],
            name="fk_investigations_started_by",
        ),
        CheckConstraint(
            "outcome IN ('supported', 'partial', 'abstained')", name="ck_investigations_outcome"
        ),
        CheckConstraint(
            "result IN ('eligible', 'not_eligible', 'undetermined')",
            name="ck_investigations_result",
        ),
        Index("ix_investigations_case", "org_id", "case_id", "as_of"),
    )

    org_id: Mapped[str] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(primary_key=True)
    case_id: Mapped[str]
    order_id: Mapped[str]
    as_of: Mapped[datetime]
    started_by: Mapped[str]
    outcome: Mapped[str]
    result: Mapped[str]
    reason: Mapped[str]
    investigation_type: Mapped[str | None]
    business_days_late: Mapped[int | None]
    conditions: Mapped[list[Any]]
    policy_versions: Mapped[list[Any]]
    findings: Mapped[list[Any]]
    gaps: Mapped[list[Any]]
    evidence: Mapped[list[Any]]
    draft_summary: Mapped[str | None]
    facts_hash: Mapped[str]


class TicketProposal(Base):
    """A proposed ticket and the decision about it. The content is frozen by column grants."""

    __tablename__ = "ticket_proposals"
    __table_args__ = (
        ForeignKeyConstraint(
            ["org_id", "case_id"],
            ["cases.org_id", "cases.case_id"],
            name="fk_ticket_proposals_case",
        ),
        ForeignKeyConstraint(
            ["org_id", "run_id"],
            ["investigations.org_id", "investigations.run_id"],
            name="fk_ticket_proposals_run",
        ),
        ForeignKeyConstraint(
            ["org_id", "proposed_by"],
            ["memberships.org_id", "memberships.user_id"],
            name="fk_ticket_proposals_proposed_by",
        ),
        ForeignKeyConstraint(
            ["org_id", "decided_by"],
            ["memberships.org_id", "memberships.user_id"],
            name="fk_ticket_proposals_decided_by",
        ),
        # Lets a ticket require an approved proposal. See Ticket.
        UniqueConstraint("org_id", "proposal_id", "status", name="uq_ticket_proposals_status"),
        CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'expired', 'invalidated', 'cancelled')",
            name="ck_ticket_proposals_status",
        ),
        CheckConstraint(
            "investigation_type IN ('carrier_delay', 'record_conflict')",
            name="ck_ticket_proposals_type",
        ),
        CheckConstraint("decided_by <> proposed_by", name="ck_ticket_proposals_second_person"),
        CheckConstraint(
            "(status IN ('approved', 'rejected')) = (decided_by IS NOT NULL)",
            name="ck_ticket_proposals_decided",
        ),
        CheckConstraint(
            "status <> 'rejected' OR decision_reason IS NOT NULL",
            name="ck_ticket_proposals_reason",
        ),
        Index(
            "uq_ticket_proposals_pending",
            "org_id",
            "case_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
    )

    org_id: Mapped[str] = mapped_column(primary_key=True)
    proposal_id: Mapped[str] = mapped_column(primary_key=True)
    case_id: Mapped[str]
    run_id: Mapped[str]
    order_id: Mapped[str]
    investigation_type: Mapped[str]
    summary: Mapped[str]
    payload_hash: Mapped[str]
    facts_hash: Mapped[str]
    status: Mapped[str]
    proposed_by: Mapped[str]
    proposed_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    decided_by: Mapped[str | None]
    decided_at: Mapped[datetime | None]
    decision_reason: Mapped[str | None]


class Ticket(Base):
    """The proposal is the idempotency key: one proposal can never give two tickets."""

    __tablename__ = "tickets"
    __table_args__ = (
        # Together these mean: no ticket without an approved proposal.
        ForeignKeyConstraint(
            ["org_id", "proposal_id", "proposal_status"],
            ["ticket_proposals.org_id", "ticket_proposals.proposal_id", "ticket_proposals.status"],
            name="fk_tickets_approved_proposal",
        ),
        CheckConstraint("proposal_status = 'approved'", name="ck_tickets_proposal_status"),
        ForeignKeyConstraint(
            ["org_id", "case_id"], ["cases.org_id", "cases.case_id"], name="fk_tickets_case"
        ),
        UniqueConstraint("org_id", "proposal_id", name="uq_tickets_proposal"),
        CheckConstraint("status IN ('open', 'closed')", name="ck_tickets_status"),
        CheckConstraint(
            "investigation_type IN ('carrier_delay', 'record_conflict')", name="ck_tickets_type"
        ),
        ForeignKeyConstraint(
            ["org_id", "closed_by"],
            ["memberships.org_id", "memberships.user_id"],
            name="fk_tickets_closed_by",
        ),
        CheckConstraint(
            "num_nonnulls(closed_by, close_reason, close_outcome, closed_at) ="
            " CASE WHEN status = 'closed' THEN 4 ELSE 0 END",
            name="ck_tickets_closed",
        ),
        CheckConstraint("btrim(close_reason) <> ''", name="ck_tickets_close_reason"),
        CheckConstraint(
            "close_outcome IN ('resolved', 'duplicate', 'no_action_required')",
            name="ck_tickets_outcome",
        ),
        Index(
            "uq_tickets_one_open",
            "org_id",
            "order_id",
            "investigation_type",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
    )

    org_id: Mapped[str] = mapped_column(primary_key=True)
    ticket_id: Mapped[str] = mapped_column(primary_key=True)
    proposal_id: Mapped[str]
    proposal_status: Mapped[str]
    case_id: Mapped[str]
    order_id: Mapped[str]
    investigation_type: Mapped[str]
    summary: Mapped[str]
    status: Mapped[str]
    created_at: Mapped[datetime]
    closed_by: Mapped[str | None]
    close_reason: Mapped[str | None]
    close_outcome: Mapped[str | None]
    closed_at: Mapped[datetime | None]

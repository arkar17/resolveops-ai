from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from resolveops_api.answers import MissingInformation, Outcome
from resolveops_api.eligibility import InvestigationType, Result
from resolveops_api.permissions import Audience, Permission, Role
from resolveops_api.retrieval import SearchMethod
from resolveops_api.workflow import Evidence, Finding, Gap
from resolveops_api.workflow import Outcome as InvestigationOutcome

CaseStatus = Literal[
    "open",
    "investigating",
    "investigation_failed",
    "investigated",
    "awaiting_approval",
    "executing",
    "action_completed",
    "closed",
]


class RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OrganizationOut(BaseModel):
    org_id: str
    name: str
    timezone: str


class MeOut(BaseModel):
    user_id: str
    display_name: str
    role: Role
    organization: OrganizationOut
    permissions: list[Permission]


class DevAccountOut(BaseModel):
    user_id: str
    display_name: str
    role: Role
    organization_name: str


class DevSignInIn(RequestModel):
    user_id: Annotated[str, StringConstraints(max_length=64)]


class CaseCreateIn(RequestModel):
    order_id: Annotated[
        str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Z]{2}-[0-9]{4,10}$")
    ] = Field(description="Must exist in your organization.", examples=["NS-1001"])
    customer_question: Annotated[
        str,
        # PostgreSQL text cannot hold NUL characters.
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=2000, pattern=r"^[^\x00]*$"
        ),
    ]


class CaseOut(BaseModel):
    org_id: str
    case_id: str
    order_id: str
    type: Literal["delivery_delay"]
    status: CaseStatus
    customer_question: str
    created_by: str | None = Field(description="Null when the system created the case.")
    created_by_name: str | None
    assigned_to: str | None
    assigned_to_name: str | None
    created_at: datetime
    closed_by: str | None
    closed_by_name: str | None
    closed_at: datetime | None
    close_reason: str | None


class CaseListOut(BaseModel):
    items: list[CaseOut]
    total: int


class ConditionOut(BaseModel):
    text: str
    met: bool


class InvestigationOut(BaseModel):
    """What code found and decided. No AI model was involved."""

    run_id: str
    case_id: str
    order_id: str
    as_of: datetime
    started_by: str
    outcome: InvestigationOutcome
    result: Result = Field(description="Whether a ticket is permitted. Undetermined never is.")
    reason: str = Field(description="A fixed code.")
    investigation_type: InvestigationType | None
    business_days_late: int | None
    conditions: list[ConditionOut] = Field(description="All conditions of a carrier-delay ticket.")
    policy_versions: list[str]
    findings: list[Finding]
    gaps: list[Gap]
    evidence: list[Evidence]
    draft_summary: str | None


ProposalStatus = Literal["pending", "approved", "rejected", "expired", "invalidated", "cancelled"]
Summary = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=500, pattern=r"^[^\x00]*$"),
]


class ProposalIn(RequestModel):
    run_id: Annotated[str, StringConstraints(max_length=64)]
    summary: Summary


TicketOutcome = Literal["resolved", "duplicate", "no_action_required"]


class CloseCaseIn(RequestModel):
    reason: Summary


class ReopenCaseIn(RequestModel):
    reason: Summary


class CaseClosureOut(BaseModel):
    """An earlier closure of a case that was reopened later."""

    closed_by: str
    closed_by_name: str | None
    closed_at: datetime
    close_reason: str
    reopened_by: str
    reopened_by_name: str | None
    reopened_at: datetime
    reopen_reason: str


class CaseClosureListOut(BaseModel):
    items: list[CaseClosureOut]
    total: int


class CloseTicketIn(CloseCaseIn):
    outcome: TicketOutcome


class TicketOut(BaseModel):
    ticket_id: str
    case_id: str
    proposal_id: str
    order_id: str
    investigation_type: InvestigationType
    summary: str
    status: Literal["open", "closed"]
    created_at: datetime
    closed_by: str | None
    closed_by_name: str | None
    closed_at: datetime | None
    close_outcome: TicketOutcome | None
    close_reason: str | None


class TicketListOut(BaseModel):
    items: list[TicketOut]
    total: int


class ReplyDraftOut(BaseModel):
    """A first text for the agent. It is not stored, and nothing is sent."""

    run_id: str = Field(description="The investigation whose records were checked again.")
    text: str
    sources: list[str] = Field(description="The records behind it. Not for the customer.")


class ApproveIn(RequestModel):
    payload_hash: Annotated[str, StringConstraints(max_length=100)] = Field(
        description="From the proposal that the reviewer read."
    )


class RejectIn(ApproveIn):
    reason: Summary


class ProposalOut(BaseModel):
    proposal_id: str
    case_id: str
    run_id: str
    order_id: str
    investigation_type: InvestigationType
    summary: str
    payload_hash: str
    status: ProposalStatus
    proposed_by: str
    proposed_by_name: str
    proposed_at: datetime
    expires_at: datetime
    decided_by: str | None = Field(description="Null unless a reviewer approved or rejected it.")
    decided_by_name: str | None
    decided_at: datetime | None
    decision_reason: str | None
    ticket_id: str | None


class ProposalListOut(BaseModel):
    items: list[ProposalOut]
    total: int


class ProposalDetailOut(ProposalOut):
    investigation: InvestigationOut


class AuditEventOut(BaseModel):
    org_id: str
    event_id: str
    occurred_at: datetime
    actor_type: Literal["user", "system"]
    actor_id: str
    actor_name: str | None
    actor_role: Role | None
    event_type: str
    case_id: str | None
    target_type: str
    target_id: str
    request_id: str | None
    details: dict[str, Any]


class AuditEventListOut(BaseModel):
    items: list[AuditEventOut]
    total: int


class HealthOut(BaseModel):
    status: Literal["ok"]


VersionStatus = Literal["draft", "published", "withdrawn"]


class VersionSummaryOut(BaseModel):
    version: int
    title: str
    status: VersionStatus
    in_force: bool = Field(description="Published, and in force at the time of this response.")
    effective_from: datetime
    effective_to: datetime | None = Field(description="Exclusive. Null means no end date.")
    source_format: Literal["markdown", "text"]
    source_hash: str
    ingestion_status: Literal["ready", "failed"]
    ingestion_message: str | None
    chunker: str
    passage_count: int
    uploaded_by: str | None = Field(description="Null when the system loaded the document.")
    uploaded_by_name: str | None
    uploaded_at: datetime
    published_at: datetime | None
    withdrawn_at: datetime | None
    decides_about_tickets: bool = Field(description="Publishing it needs rule values.")
    rule_parameters: dict[str, Any] | None = Field(
        description="The confirmed values that code uses. Null means that nobody confirmed any."
    )


class DocumentOut(BaseModel):
    org_id: str
    policy_id: str
    audience: Audience
    versions: list[VersionSummaryOut] = Field(description="Newest first.")


class DocumentListOut(BaseModel):
    items: list[DocumentOut]
    total: int


class PublishIn(RequestModel):
    rule_parameters: dict[str, Any] | None = Field(
        default=None,
        description="Required for POL-DELAY and POL-HOLD, see docs/data-contracts.md.",
    )


class PassageOut(BaseModel):
    passage_id: str
    section: str
    heading: str | None
    text: str
    start_offset: int = Field(description="Counted in Unicode code points.")
    end_offset: int
    content_hash: str


class VersionDetailOut(VersionSummaryOut):
    org_id: str
    policy_id: str
    audience: Audience
    source_text: str
    passages: list[PassageOut]


class UploadOut(BaseModel):
    policy_id: str
    version: int
    already_exists: bool = Field(
        description="True when this text and start date were uploaded before. Nothing changed."
    )
    ingestion_status: Literal["ready", "failed"]


class SnippetPart(BaseModel):
    text: str
    match: bool


class SearchResultOut(BaseModel):
    passage_id: str
    policy_id: str
    version: int
    title: str
    section: str
    heading: str | None
    snippet: list[SnippetPart]
    score: float = Field(description="Only for ordering results. It is not a probability.")
    effective_from: datetime
    effective_to: datetime | None


class SearchMethodsOut(BaseModel):
    default: SearchMethod
    methods: list[SearchMethod]


class SearchOut(BaseModel):
    as_of: datetime
    method: SearchMethod
    configuration: str
    terms: list[str] = Field(description="The normalized words that were searched for.")
    items: list[SearchResultOut]


class AnswerIn(RequestModel):
    question: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=300, pattern=r"^[^\x00-\x1f]*$"
        ),
    ]
    method: SearchMethod | None = Field(
        default=None, description="How to search for evidence. The default is that of search."
    )


class AnswerOptionsOut(BaseModel):
    provider: Literal["none", "demo"] = Field(
        description="none: no AI model is connected. demo: scripted answers, not an AI model."
    )
    demo_questions: list[str]
    retention_days: int


class CitationOut(BaseModel):
    passage_id: str
    policy_id: str
    version: int
    section: str
    title: str
    heading: str | None
    quote: str
    start: int = Field(description="Position in the passage, in Unicode code points.")
    end: int


class ClaimOut(BaseModel):
    text: str
    citations: list[CitationOut]
    unsupported_numbers: list[str] = Field(
        description="Numbers found in neither the cited passages nor the question."
    )


class EvidenceOut(BaseModel):
    passage_id: str
    policy_id: str
    version: int
    section: str
    title: str
    heading: str | None
    text: str
    cited: bool
    in_force: bool = Field(description="At the time of this response.")


class AnswerRunOut(BaseModel):
    """How the answer was made."""

    retrieval_method: SearchMethod
    retrieval_configuration: str
    retrieval_ms: int
    provider: str | None = Field(description="Null when no provider was asked.")
    model: str | None
    prompt_version: str | None
    generation_ms: int | None
    input_tokens: int | None
    output_tokens: int | None


class AnswerSummaryOut(BaseModel):
    answer_id: str
    question: str
    outcome: Outcome
    is_demo: bool = Field(description="A scripted answer. No AI model was involved.")
    asked_at: datetime


class AnswerListOut(BaseModel):
    items: list[AnswerSummaryOut]
    total: int


class AnswerOut(AnswerSummaryOut):
    """Citations are checked against the supplied passages. Their meaning is not checked."""

    failure_code: str | None = Field(description="Set only when no conclusion was reached.")
    direct_answer: Literal["yes", "no"] | None = Field(
        description="For a yes-or-no question. Its meaning is not checked, so read the claims."
    )
    claims: list[ClaimOut]
    limitations: list[str]
    missing_information: list[MissingInformation]
    evidence: list[EvidenceOut] = Field(description="Every passage that was supplied.")
    evidence_in_force: bool = Field(description="False if any supplied policy has since changed.")
    expires_at: datetime
    run: AnswerRunOut


class ExplanationOptionsOut(BaseModel):
    provider: Literal["off", "demo"]


class ExplanationCitationOut(BaseModel):
    passage_id: str
    quote: str


class ExplanationClaimOut(BaseModel):
    text: str
    citations: list[ExplanationCitationOut]


class ExplanationOut(BaseModel):
    """EXPERIMENTAL. It explains a policy rule. The result of the case is in the investigation."""

    run_id: str
    status: Literal["explained", "not_offered", "unavailable", "refused", "policies_changed"]
    question: str | None
    direct_answer: Literal["yes", "no"] | None
    claims: list[ExplanationClaimOut]
    failure_code: str | None
    is_demo: bool
    provider: str | None
    model: str | None
    prompt_version: str | None
    generation_ms: int | None

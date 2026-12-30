import type {
  AnswerSummary,
  AuditEvent,
  Case,
  Investigation,
  Me,
  PolicyDocument,
  Proposal,
  SearchMethod,
  Ticket,
  VersionSummary,
} from "./api";

export const METHOD_LABELS: Record<SearchMethod, string> = {
  hybrid: "Hybrid",
  semantic: "Semantic",
  bm25: "BM25 keyword",
  "full-text": "Full-text keyword",
};

export const OUTCOME_LABELS: Record<AnswerSummary["outcome"], string> = {
  answered: "Answered",
  partially_answered: "Partly answered",
  insufficient_evidence: "Not answered by the policies",
  conflicting_evidence: "Policies conflict",
  generation_unavailable: "Could not be answered",
  invalid_generation: "Answer rejected",
  evidence_changed: "Policies changed",
};

export function formatTime(value: string, timeZone: string): string {
  return new Intl.DateTimeFormat("en-GB", {
    timeZone,
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(value));
}

export function formatDay(value: string | number, timeZone: string): string {
  return new Intl.DateTimeFormat("en-GB", {
    timeZone,
    day: "numeric",
    month: "short",
    year: "numeric",
  }).format(new Date(value));
}

/** The stored end is exclusive, so the last day in force is just before it. */
export function formatEffectiveDates(
  item: Pick<VersionSummary, "effective_from" | "effective_to">,
  timeZone: string,
): string {
  const from = formatDay(item.effective_from, timeZone);
  if (!item.effective_to) return `From ${from}`;
  return `${from} to ${formatDay(new Date(item.effective_to).getTime() - 1, timeZone)}`;
}

export const audienceLabels: Record<PolicyDocument["audience"], string> = {
  all_staff: "All staff",
  reviewers: "Reviewers and admins",
  admins: "Admins only",
};

/** What a reader needs to know: may this version be used now? */
export function versionLabel(version: VersionSummary): string {
  if (version.status === "draft") return "Draft";
  if (version.status === "withdrawn") return "Withdrawn";
  if (version.in_force) return "In force";
  return new Date(version.effective_from) > new Date() ? "Scheduled" : "Superseded";
}

export const systemActor = "System (sample data)";

export const roleLabels: Record<Me["role"], string> = {
  admin: "Admin",
  support_agent: "Support Agent",
  reviewer: "Reviewer",
};

export const statusLabels: Record<Case["status"], string> = {
  open: "Open",
  investigating: "Investigating",
  investigation_failed: "Investigation failed",
  investigated: "Investigated",
  awaiting_approval: "Awaiting approval",
  executing: "Creating ticket",
  action_completed: "Ticket created",
  closed: "Closed",
};

export const typeLabels: Record<Case["type"], string> = { delivery_delay: "Delivery delay" };

export const investigationTypeLabels: Record<Proposal["investigation_type"], string> = {
  carrier_delay: "Carrier delay",
  record_conflict: "Record conflict",
};

export const resultLabels: Record<Investigation["result"], string> = {
  eligible: "Ticket permitted",
  not_eligible: "No ticket permitted",
  undetermined: "Cannot be decided",
};

export const ticketOutcomeLabels: Record<NonNullable<Ticket["close_outcome"]>, string> = {
  resolved: "Resolved",
  duplicate: "Duplicate",
  no_action_required: "No action required",
};

export const proposalLabels: Record<Proposal["status"], string> = {
  pending: "Waiting for a reviewer",
  approved: "Approved",
  rejected: "Rejected",
  expired: "Expired",
  invalidated: "Facts changed",
  cancelled: "Withdrawn",
};

/** Why the system ended a proposal. A reviewer's own reason is shown as it is. */
export function decisionReason(proposal: Proposal): string | null {
  if (proposal.status !== "invalidated") return proposal.decision_reason;
  return proposal.decision_reason === "open_ticket_exists"
    ? "Another ticket of this type was opened for the order."
    : "The records or policies changed after the proposal.";
}

const eventLabels: Record<string, string> = {
  "case.created": "Case created",
  "session.signed_in": "Signed in",
  "session.signed_out": "Signed out",
  "access.denied": "Access denied",
  "document.uploaded": "Document uploaded",
  "document.published": "Document published",
  "document.withdrawn": "Document withdrawn",
  "answer.recorded": "Policy question asked",
  "investigation.completed": "Investigation completed",
  "approval.requested": "Ticket proposed",
  "approval.approved": "Proposal approved",
  "approval.rejected": "Proposal rejected",
  "approval.cancelled": "Proposal withdrawn",
  "approval.expired": "Proposal expired",
  "approval.invalidated": "Proposal ended, facts changed",
  "ticket.created": "Ticket created",
  "ticket.closed": "Ticket closed",
  "case.closed": "Case closed",
  "case.reopened": "Case reopened",
};

export function eventLabel(event: AuditEvent): string {
  return eventLabels[event.event_type] ?? event.event_type;
}

export function actorLabel(event: AuditEvent): string {
  if (event.actor_type === "system") {
    return event.actor_id === "seed" ? systemActor : "System";
  }
  const name = event.actor_name ?? event.actor_id;
  return event.actor_role ? `${name}, ${roleLabels[event.actor_role]}` : name;
}

export function pageNumber(value: string | string[] | undefined): number {
  const page = Number(Array.isArray(value) ? value[0] : value);
  return Number.isInteger(page) && page >= 1 && page <= 1000 ? page : 1;
}

import type { Proposal } from "@/lib/api";
import {
  decisionReason,
  formatTime,
  investigationTypeLabels,
  proposalLabels,
} from "@/lib/format";

export function ProposalFacts({ proposal, timeZone }: { proposal: Proposal; timeZone: string }) {
  const reason = decisionReason(proposal);
  return (
    <dl>
      <dt>Status</dt>
      <dd>
        <span className={`badge badge-${proposal.status}`}>{proposalLabels[proposal.status]}</span>
      </dd>
      <dt>Ticket type</dt>
      <dd>{investigationTypeLabels[proposal.investigation_type]}</dd>
      <dt>Summary</dt>
      <dd className="asked">{proposal.summary}</dd>
      <dt>Proposed by</dt>
      <dd>
        {proposal.proposed_by_name}, {formatTime(proposal.proposed_at, timeZone)}
      </dd>
      {proposal.status === "pending" && (
        <>
          <dt>Expires</dt>
          <dd>{formatTime(proposal.expires_at, timeZone)}</dd>
        </>
      )}
      {proposal.decided_by_name && proposal.decided_at && (
        <>
          <dt>Decided by</dt>
          <dd>
            {proposal.decided_by_name}, {formatTime(proposal.decided_at, timeZone)}
          </dd>
        </>
      )}
      {reason && (
        <>
          <dt>Reason</dt>
          <dd className="asked">{reason}</dd>
        </>
      )}
      {proposal.ticket_id && (
        <>
          <dt>Ticket</dt>
          <dd className="identifier">{proposal.ticket_id}</dd>
        </>
      )}
    </dl>
  );
}

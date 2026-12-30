import type { Ticket } from "@/lib/api";
import { formatTime, investigationTypeLabels, ticketOutcomeLabels } from "@/lib/format";

export function TicketFacts({ ticket, timeZone }: { ticket: Ticket; timeZone: string }) {
  return (
    <dl>
      <dt>Ticket</dt>
      <dd className="identifier">{ticket.ticket_id}</dd>
      <dt>Status</dt>
      <dd>
        <span className={`badge badge-${ticket.status}`}>
          {ticket.status === "open" ? "Open" : "Closed"}
        </span>
      </dd>
      <dt>Ticket type</dt>
      <dd>{investigationTypeLabels[ticket.investigation_type]}</dd>
      <dt>Created</dt>
      <dd>{formatTime(ticket.created_at, timeZone)}</dd>
      {ticket.close_outcome && ticket.closed_at && (
        <>
          <dt>Outcome</dt>
          <dd>{ticketOutcomeLabels[ticket.close_outcome]}</dd>
          <dt>Reason</dt>
          <dd className="asked">{ticket.close_reason}</dd>
          <dt>Closed by</dt>
          <dd>
            {ticket.closed_by_name ?? ticket.closed_by}, {formatTime(ticket.closed_at, timeZone)}
          </dd>
        </>
      )}
    </dl>
  );
}

import type { Metadata } from "next";
import Link from "next/link";

import { InvestigationResult } from "@/components/investigation-result";
import { ProposalFacts } from "@/components/proposal-facts";
import { ReplyDraft } from "@/components/reply-draft";
import { RuleExplanation } from "@/components/rule-explanation";
import { StatusBadge } from "@/components/status-badge";
import { TicketFacts } from "@/components/ticket-facts";
import {
  getCase,
  getCaseClosures,
  getCaseEvents,
  getCaseProposals,
  getCaseTickets,
  getExplanationOptions,
  getLatestInvestigation,
  getMe,
} from "@/lib/api";
import { actorLabel, eventLabel, formatTime, systemActor, typeLabels } from "@/lib/format";

import {
  CloseCaseForm,
  CloseTicketForm,
  InvestigateButton,
  ProposalForm,
  ReopenCaseForm,
  WithdrawButton,
} from "@/components/case-actions";

export const metadata: Metadata = { title: "Case" };

export default async function CasePage({ params }: PageProps<"/cases/[caseId]">) {
  const { caseId } = await params;
  // First, because reading the case also records proposals that have expired.
  const item = await getCase(caseId);
  const [me, events, investigation, proposals, tickets, closures, explanations] = await Promise.all([
    getMe(),
    getCaseEvents(caseId),
    getLatestInvestigation(caseId),
    getCaseProposals(caseId),
    getCaseTickets(caseId),
    getCaseClosures(caseId),
    getExplanationOptions(),
  ]);
  const { timezone } = me.organization;
  // Only what to show. The API makes the real decisions.
  const ticketOpen = tickets.items.some((ticket) => ticket.status === "open");
  // No proposal is waiting, and no ticket is open.
  const idle =
    ["open", "investigated", "investigation_failed", "action_completed"].includes(item.status) &&
    !ticketOpen;
  // A case is "open" with an investigation only after it was reopened.
  const beforeReopening = item.status === "open" && investigation !== null;
  const canInvestigate = me.permissions.includes("investigation.run") && idle;
  const usedUp = proposals.items.some(
    (p) =>
      p.run_id === investigation?.run_id && (p.status === "expired" || p.status === "invalidated"),
  );
  const canPropose =
    me.permissions.includes("proposal.submit") &&
    item.status === "investigated" &&
    investigation?.result === "eligible" &&
    !usedUp;
  return (
    <>
      <p>
        <Link href="/cases">Back to cases</Link>
      </p>
      <div className="page-heading">
        <h1>Order {item.order_id}</h1>
        <StatusBadge status={item.status} />
      </div>
      <div className="case-layout">
        <div>
          <section>
            <h2>Customer question</h2>
            <blockquote>{item.customer_question}</blockquote>
          </section>
          <section>
            <h2>Investigation</h2>
            {beforeReopening && (
              <p role="note" className="notice">
                This investigation is from before the case was reopened. Run a new one before you
                reply or propose a ticket.
              </p>
            )}
            {investigation ? (
              <InvestigationResult investigation={investigation} timeZone={timezone} />
            ) : (
              <p className="empty">This case has not been investigated yet.</p>
            )}
            {canInvestigate && <InvestigateButton caseId={caseId} again={investigation !== null} />}
          </section>
          {explanations.provider !== "off" &&
            investigation &&
            !beforeReopening &&
            item.status !== "closed" &&
            me.permissions.includes("investigation.run") && (
              <section>
                <h2>Rule explanation (experimental)</h2>
                <RuleExplanation key={investigation.run_id} caseId={caseId} />
              </section>
            )}
          {canPropose && investigation && (
            <section>
              <h2>Propose a ticket</h2>
              <ProposalForm
                key={investigation.run_id}
                caseId={caseId}
                runId={investigation.run_id}
                draft={investigation.draft_summary ?? ""}
              />
            </section>
          )}
          {proposals.items.length > 0 && (
            <section>
              <h2>Ticket proposals</h2>
              <div className="investigation">
                {proposals.items.map((proposal) => (
                  <div key={proposal.proposal_id} className="facts">
                    <ProposalFacts proposal={proposal} timeZone={timezone} />
                    <p>
                      <Link href={`/approvals/${proposal.proposal_id}`}>Open proposal</Link>
                    </p>
                    {proposal.status === "pending" && proposal.proposed_by === me.user_id && (
                      <WithdrawButton proposalId={proposal.proposal_id} />
                    )}
                  </div>
                ))}
              </div>
            </section>
          )}
          {tickets.items.length > 0 && (
            <section>
              <h2>Tickets</h2>
              <div className="investigation">
                {tickets.items.map((ticket) => (
                  <div key={ticket.ticket_id} className="facts">
                    <TicketFacts ticket={ticket} timeZone={timezone} />
                    {ticket.status === "open" && me.permissions.includes("ticket.close") && (
                      <CloseTicketForm ticketId={ticket.ticket_id} />
                    )}
                  </div>
                ))}
              </div>
            </section>
          )}
          {investigation &&
            !beforeReopening &&
            item.status !== "closed" &&
            me.permissions.includes("reply.draft") && (
              <section>
                <h2>Reply to the customer</h2>
                {/* A new investigation removes the draft, because the facts may differ. */}
                <ReplyDraft key={investigation.run_id} caseId={caseId} />
              </section>
            )}
          {item.status === "closed" && me.permissions.includes("case.reopen") && (
            <section>
              <h2>Reopen this case</h2>
              <ReopenCaseForm caseId={caseId} />
            </section>
          )}
          {item.status !== "closed" && me.permissions.includes("case.close") && (
            <section>
              <h2>Close this case</h2>
              {idle ? (
                <CloseCaseForm caseId={caseId} />
              ) : (
                <p className="muted">
                  {ticketOpen
                    ? "Close the open ticket first."
                    : "A ticket proposal is waiting for a decision."}
                </p>
              )}
            </section>
          )}
          {closures.items.length > 0 && (
            <section>
              <h2>Earlier closures</h2>
              <div className="investigation">
                {closures.items.map((closure) => (
                  <dl key={closure.closed_at} className="facts">
                    <dt>Closed</dt>
                    <dd>
                      {closure.closed_by_name ?? closure.closed_by},{" "}
                      {formatTime(closure.closed_at, timezone)}
                    </dd>
                    <dt>Reason for closing</dt>
                    <dd className="asked">{closure.close_reason}</dd>
                    <dt>Reopened</dt>
                    <dd>
                      {closure.reopened_by_name ?? closure.reopened_by},{" "}
                      {formatTime(closure.reopened_at, timezone)}
                    </dd>
                    <dt>Reason for reopening</dt>
                    <dd className="asked">{closure.reopen_reason}</dd>
                  </dl>
                ))}
              </div>
            </section>
          )}
          <section>
            <h2>Activity</h2>
            {events.items.length === 0 ? (
              <p className="empty">No activity has been recorded.</p>
            ) : (
              <ol className="timeline">
                {events.items.map((event) => (
                  <li key={event.event_id}>
                    <strong>{eventLabel(event)}</strong>
                    <span className="muted">
                      {actorLabel(event)} · {formatTime(event.occurred_at, timezone)}
                    </span>
                  </li>
                ))}
              </ol>
            )}
            {events.total > events.items.length && (
              <p className="muted">
                Showing the latest {events.items.length} of {events.total} events.
              </p>
            )}
          </section>
        </div>
        <section className="facts" aria-labelledby="facts-heading">
          <h2 id="facts-heading">Case details</h2>
          <dl>
            <dt>Type</dt>
            <dd>{typeLabels[item.type]}</dd>
            <dt>Assigned to</dt>
            <dd>{item.assigned_to_name ?? "Nobody"}</dd>
            <dt>Created by</dt>
            <dd>{item.created_by_name ?? systemActor}</dd>
            <dt>Created</dt>
            <dd>{formatTime(item.created_at, timezone)}</dd>
            {item.closed_at && (
              <>
                <dt>Closed</dt>
                <dd>
                  {item.closed_by_name ?? item.closed_by}, {formatTime(item.closed_at, timezone)}
                </dd>
                <dt>Reason for closing</dt>
                <dd className="asked">{item.close_reason}</dd>
              </>
            )}
            <dt>Timezone</dt>
            <dd>{timezone}</dd>
            <dt>Case ID</dt>
            <dd className="identifier">{item.case_id}</dd>
          </dl>
        </section>
      </div>
    </>
  );
}

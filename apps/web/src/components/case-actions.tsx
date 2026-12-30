"use client";

import { useRouter } from "next/navigation";
import { type FormEvent, useState } from "react";

import type { Ticket } from "@/lib/api";
import { ticketOutcomeLabels } from "@/lib/format";
import { submit } from "@/lib/submit";

/** Sends one change, then shows the new state of the page, also after a refusal. */
function useChange() {
  const router = useRouter();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string>();

  async function run(path: string, body?: unknown) {
    setPending(true);
    setError(undefined);
    const result = await submit(path, body);
    if (!result.ok) {
      setError(
        result.error.code === "invalid_request"
          ? "Enter a text of up to 500 characters."
          : result.error.message,
      );
    }
    router.refresh();
    setPending(false);
  }

  const message = error && (
    <p role="alert" className="field-error">
      {error}
    </p>
  );
  return { pending, run, message };
}

export function InvestigateButton({ caseId, again }: { caseId: string; again: boolean }) {
  const { pending, run, message } = useChange();
  return (
    <div className="form">
      <button
        type="button"
        className={again ? "button button-plain" : "button"}
        disabled={pending}
        onClick={() => run(`/api/cases/${caseId}/investigations`)}
      >
        {pending ? "Investigating…" : again ? "Investigate again" : "Run investigation"}
      </button>
      {message}
    </div>
  );
}

export function ProposalForm(props: { caseId: string; runId: string; draft: string }) {
  const { pending, run, message } = useChange();

  function propose(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const summary = new FormData(event.currentTarget).get("summary");
    void run(`/api/cases/${props.caseId}/proposals`, { run_id: props.runId, summary });
  }

  return (
    <form className="form" onSubmit={propose}>
      <label htmlFor="summary">Ticket summary</label>
      <textarea
        id="summary"
        name="summary"
        required
        maxLength={500}
        rows={4}
        defaultValue={props.draft}
        aria-describedby="summary-help"
      />
      <p id="summary-help" className="muted small">
        State only what the evidence shows. You cannot change the text after proposing it. A
        reviewer must approve it before a ticket exists.
      </p>
      <button type="submit" className="button" disabled={pending}>
        {pending ? "Proposing…" : "Propose ticket"}
      </button>
      {message}
    </form>
  );
}

export function WithdrawButton({ proposalId }: { proposalId: string }) {
  const { pending, run, message } = useChange();
  return (
    <div>
      <button
        type="button"
        className="button button-secondary"
        disabled={pending}
        onClick={() => run(`/api/proposals/${proposalId}/withdraw`)}
      >
        Withdraw proposal
      </button>
      {message}
    </div>
  );
}

export function CloseTicketForm({ ticketId }: { ticketId: string }) {
  const { pending, run, message } = useChange();

  function close(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    void run(`/api/tickets/${ticketId}/close`, {
      outcome: values.get("outcome"),
      reason: values.get("reason"),
    });
  }

  return (
    <form className="form" onSubmit={close}>
      <label htmlFor="outcome">Outcome</label>
      <select id="outcome" name="outcome" required defaultValue="">
        <option value="" disabled>
          Choose an outcome
        </option>
        {(Object.keys(ticketOutcomeLabels) as NonNullable<Ticket["close_outcome"]>[]).map(
          (outcome) => (
            <option key={outcome} value={outcome}>
              {ticketOutcomeLabels[outcome]}
            </option>
          ),
        )}
      </select>
      <label htmlFor="ticket-reason">Reason for closing the ticket</label>
      <textarea id="ticket-reason" name="reason" required maxLength={500} rows={2} />
      <button type="submit" className="button" disabled={pending}>
        Close ticket
      </button>
      <p className="muted small">A closed ticket cannot be opened again.</p>
      {message}
    </form>
  );
}

export function CloseCaseForm({ caseId }: { caseId: string }) {
  const { pending, run, message } = useChange();

  function close(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const reason = new FormData(event.currentTarget).get("reason");
    void run(`/api/cases/${caseId}/close`, { reason });
  }

  return (
    <form className="form" onSubmit={close}>
      <label htmlFor="case-reason">Reason for closing the case</label>
      <textarea id="case-reason" name="reason" required maxLength={500} rows={2} />
      <button type="submit" className="button button-secondary" disabled={pending}>
        Close case
      </button>
      <p className="muted small">An agent can reopen it later. The history stays.</p>
      {message}
    </form>
  );
}

export function ReopenCaseForm({ caseId }: { caseId: string }) {
  const { pending, run, message } = useChange();

  function reopen(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const reason = new FormData(event.currentTarget).get("reason");
    void run(`/api/cases/${caseId}/reopen`, { reason });
  }

  return (
    <form className="form" onSubmit={reopen}>
      <label htmlFor="reopen-reason">Reason for reopening the case</label>
      <textarea id="reopen-reason" name="reason" required maxLength={500} rows={2} />
      <button type="submit" className="button" disabled={pending}>
        Reopen case
      </button>
      <p className="muted small">
        Its tickets stay closed. A new ticket needs a new investigation and a new approval.
      </p>
      {message}
    </form>
  );
}

export function DecisionForm(props: { proposalId: string; payloadHash: string }) {
  const { pending, run, message } = useChange();
  const path = `/api/proposals/${props.proposalId}`;

  function reject(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const reason = new FormData(event.currentTarget).get("reason");
    void run(`${path}/reject`, { payload_hash: props.payloadHash, reason });
  }

  return (
    <div>
      <p className="muted">
        Compare the summary with the evidence first. The records are read again when you approve. If
        they changed, no ticket is created.
      </p>
      <form className="form" onSubmit={reject}>
        <button
          type="button"
          className="button"
          disabled={pending}
          onClick={() => run(`${path}/approve`, { payload_hash: props.payloadHash })}
        >
          Approve and create ticket
        </button>
        <label htmlFor="reason">Reason for a rejection</label>
        <textarea id="reason" name="reason" required maxLength={500} rows={3} />
        <button type="submit" className="button button-secondary" disabled={pending}>
          Reject
        </button>
      </form>
      {message}
    </div>
  );
}

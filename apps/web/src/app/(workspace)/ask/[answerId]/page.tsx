import type { Metadata } from "next";
import Link from "next/link";

import { type Answer, getAnswer, getMe } from "@/lib/api";
import { formatTime, METHOD_LABELS, OUTCOME_LABELS } from "@/lib/format";

export const metadata: Metadata = { title: "Policy answer" };

type Passage = Pick<Answer["evidence"][number], "policy_id" | "version" | "section">;

const ABOUT: Record<Answer["outcome"], string> = {
  answered: "Check each quotation before you rely on it.",
  partially_answered: "The policies answer only part of this question.",
  insufficient_evidence:
    "The policy passages that were found do not answer this question. No answer was written.",
  conflicting_evidence:
    "The policies give different rules, and nothing in them says which one applies. Ask the policy owner before you act.",
  generation_unavailable:
    "No answer was written. This does not mean that the policies have no answer.",
  invalid_generation:
    "An answer was written, but it failed the checks, so it is not shown. This does not mean that the policies have no answer.",
  evidence_changed:
    "A policy was published, withdrawn or replaced while the answer was being written, so it is not shown. Ask again.",
};

const FAILURES: Record<string, string> = {
  not_configured: "No AI model is connected yet.",
  not_a_demo_question: "Demo mode knows only the demo questions.",
  timeout: "The model took too long.",
  rate_limited: "The model is receiving too many requests. Try again soon.",
  model_declined: "The model declined to answer this question.",
  unknown_passage: "It cited a passage that was not supplied.",
  quote_mismatch: "It contained a quotation that is not in the policy.",
  quote_too_short: "A quotation was too short to check.",
  missing_citation: "It contained a statement without a citation.",
  order_statement: "It made a statement about an order, but no order record was available.",
  withheld_text: "It quoted text that was written for an AI system, not for staff.",
  instruction_in_output: "It repeated an instruction to an AI system.",
  dropped_condition: "A statement left out a condition of the policy.",
  no_direct_answer: "It did not answer yes or no.",
  unexpected_direct_answer: "It answered yes or no where that is not possible.",
  missing_not_in_question: "It described missing information that you did not ask about.",
};

const MISSING = {
  policy: "Policy",
  business_record: "Business record",
  question_detail: "Detail in the question",
};

export default async function AnswerPage({ params }: PageProps<"/ask/[answerId]">) {
  const { answerId } = await params;
  const [me, answer] = await Promise.all([getMe(), getAnswer(answerId)]);
  const { claims, evidence, run } = answer;
  const failure = answer.failure_code ? FAILURES[answer.failure_code] : undefined;
  return (
    <>
      <p>
        <Link href="/ask">Ask another question</Link>
      </p>
      {answer.is_demo && (
        <p className="notice notice-warning">
          Demo result. It is a scripted example, not written by an AI model.
        </p>
      )}
      <h1 className="asked">{answer.question}</h1>
      <section aria-label="Result" className="answer">
        <p>
          <span className={`badge badge-${answer.outcome}`}>{OUTCOME_LABELS[answer.outcome]}</span>
        </p>
        <p>
          {ABOUT[answer.outcome]} {failure}
        </p>
        {answer.direct_answer && (
          <p>
            <strong>{answer.direct_answer === "yes" ? "Yes." : "No."}</strong>
          </p>
        )}
        {claims.length > 0 && !answer.evidence_in_force && (
          <p className="notice notice-warning">
            A policy used for this answer has changed since then. Ask again for a current answer.
          </p>
        )}
        {claims.length > 0 && (
          <ol className="claims">
            {claims.map((claim, index) => (
              <li key={index}>
                <p>{claim.text}</p>
                {claim.unsupported_numbers.length > 0 && (
                  <p className="field-error">
                    Check this statement. The cited text does not contain:{" "}
                    {claim.unsupported_numbers.join(", ")}
                  </p>
                )}
                {claim.citations.map((citation, position) => (
                  <figure key={position}>
                    <blockquote>{citation.quote}</blockquote>
                    <figcaption className="muted small">
                      <Link href={passageLink(citation)}>
                        {citation.title}, version {citation.version}
                        {citation.heading && `: ${citation.heading}`}
                      </Link>{" "}
                      <span className="identifier">{citation.passage_id}</span>
                    </figcaption>
                  </figure>
                ))}
              </li>
            ))}
          </ol>
        )}
      </section>
      {answer.missing_information.length > 0 && (
        <section>
          <h2>What is missing</h2>
          <ul>
            {answer.missing_information.map((item, index) => (
              <li key={index}>
                {MISSING[item.kind]}: {item.description}
              </li>
            ))}
          </ul>
        </section>
      )}
      {answer.limitations.length > 0 && (
        <section>
          <h2>Limits of this answer</h2>
          <ul>
            {answer.limitations.map((item, index) => (
              <li key={index}>{item}</li>
            ))}
          </ul>
        </section>
      )}
      {claims.length > 0 && (
        <p className="muted small">
          The quotations were checked and are in the policies. Whether they support each statement
          {answer.direct_answer && ", and the yes or no,"} was not checked. &ldquo;What is missing&rdquo; and &ldquo;Limits&rdquo; have no citations.
        </p>
      )}
      <details>
        <summary>Policy passages that were found ({evidence.length})</summary>
        <p className="muted small">
          Search always returns the closest passages, so some may not be relevant.
        </p>
        <ol className="results">
          {evidence.map((item) => (
            <li key={item.passage_id}>
              <h3>
                <Link href={passageLink(item)}>{item.heading ?? item.title}</Link>
              </h3>
              <p className="muted small">
                {item.title}, version {item.version} ·{" "}
                <span className="identifier">{item.passage_id}</span>
                {item.cited && " · Cited"}
                {!item.in_force && " · No longer in force"}
              </p>
              <p className="snippet">{item.text}</p>
            </li>
          ))}
        </ol>
      </details>
      <details>
        <summary>How this result was made</summary>
        <dl className="facts">
          <dt>Asked</dt>
          <dd>{formatTime(answer.asked_at, me.organization.timezone)}</dd>
          <dt>Deleted after</dt>
          <dd>{formatTime(answer.expires_at, me.organization.timezone)}</dd>
          <dt>Search</dt>
          <dd>
            {METHOD_LABELS[run.retrieval_method]}, {run.retrieval_ms} ms{" "}
            <span className="identifier">{run.retrieval_configuration}</span>
          </dd>
          <dt>Written by</dt>
          <dd>
            {run.provider ? (
              <span className="identifier">
                {run.provider}, {run.model}, {run.prompt_version}
              </span>
            ) : (
              "No model was asked"
            )}
          </dd>
          {run.generation_ms !== null && (
            <>
              <dt>Writing time</dt>
              <dd>{run.generation_ms} ms</dd>
            </>
          )}
          {run.input_tokens !== null && (
            <>
              <dt>Tokens</dt>
              <dd>
                {run.input_tokens} in, {run.output_tokens} out
              </dd>
            </>
          )}
        </dl>
      </details>
    </>
  );
}

function passageLink({ policy_id, version, section }: Passage): string {
  return `/knowledge/${policy_id}/versions/${version}?passage=${section}`;
}

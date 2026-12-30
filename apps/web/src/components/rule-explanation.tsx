"use client";

import { useState } from "react";

import type { components } from "@/lib/api-types";
import { submit } from "@/lib/submit";

type Explanation = components["schemas"]["ExplanationOut"];

const MESSAGES: Record<Exclude<Explanation["status"], "explained">, string> = {
  not_offered: "There is no single policy rule to explain for this result.",
  unavailable: "No explanation was written. The result of the investigation does not change.",
  refused:
    "An explanation was written, but it failed the checks, so it is not shown. The result of the investigation does not change.",
  policies_changed: "A policy or the investigation has changed. Investigate again first.",
};

/** Experimental, and only there if the API has it switched on. It decides and saves nothing. */
export function RuleExplanation({ caseId }: { caseId: string }) {
  const [pending, setPending] = useState(false);
  const [result, setResult] = useState<Explanation>();
  const [problem, setProblem] = useState<string>();

  async function ask() {
    setPending(true);
    setProblem(undefined);
    const answer = await submit<Explanation>(`/api/cases/${caseId}/explanation`);
    setResult(answer.ok ? answer.data : undefined);
    if (!answer.ok) setProblem(answer.error.message);
    setPending(false);
  }

  return (
    <div className="answer">
      <p className="notice notice-warning">
        Experimental demo. The text is a scripted example, not written by an AI model. It explains a
        policy rule. It does not decide this case.
      </p>
      {result?.question && <h3>{result.question}</h3>}
      {result && result.status !== "explained" && <p>{MESSAGES[result.status]}</p>}
      {result?.direct_answer && (
        <p>
          <strong>{result.direct_answer === "yes" ? "Yes." : "No."}</strong>
        </p>
      )}
      {result && result.claims.length > 0 && (
        <ol className="claims">
          {result.claims.map((claim, index) => (
            <li key={index}>
              <p>{claim.text}</p>
              {claim.citations.map((citation, position) => (
                <figure key={position}>
                  <blockquote>{citation.quote}</blockquote>
                  <figcaption className="muted small identifier">{citation.passage_id}</figcaption>
                </figure>
              ))}
            </li>
          ))}
        </ol>
      )}
      <div className="actions">
        <button type="button" className="button button-plain" disabled={pending} onClick={ask}>
          {pending ? "Writing…" : "Explain the rule"}
        </button>
      </div>
      <p role={problem ? "alert" : "status"} className={problem ? "field-error" : ""}>
        {problem}
      </p>
    </div>
  );
}

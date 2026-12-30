import Link from "next/link";

import type { Investigation } from "@/lib/api";
import { formatTime, investigationTypeLabels, resultLabels } from "@/lib/format";

type Evidence = Investigation["evidence"][number];

/** A passage ID such as POL-DELAY@3#3 leads to the exact version. */
function policyLink(sourceId: string): string {
  return `/knowledge/${sourceId.replace(/#.*$/, "").replace("@", "/versions/")}`;
}

function EvidenceItem({ item }: { item: Evidence }) {
  return (
    <div id={item.evidence_id}>
      <p className="identifier">
        {item.kind === "policy_passage" ? (
          <Link href={policyLink(item.source_id)}>{item.source_id}</Link>
        ) : (
          item.source_id
        )}
      </p>
      {item.kind === "policy_passage" ? (
        <blockquote>{item.quote}</blockquote>
      ) : (
        <p>
          {item.field}: <strong>{item.value ?? "empty"}</strong>
        </p>
      )}
    </div>
  );
}

export function InvestigationResult(props: { investigation: Investigation; timeZone: string }) {
  const { investigation: run, timeZone } = props;
  const sources = new Map(run.evidence.map((item) => [item.evidence_id, item.source_id]));
  return (
    <div className="investigation">
      <div>
        <p>
          <span className={`badge badge-${run.result}`}>{resultLabels[run.result]}</span>{" "}
          {run.investigation_type && investigationTypeLabels[run.investigation_type]}
        </p>
        <p className="muted small">
          Checked {formatTime(run.as_of, timeZone)} with{" "}
          {run.policy_versions.length > 0 ? run.policy_versions.join(" and ") : "no policy in force"}
          . Fixed rules decide this. No AI model is involved.
        </p>
      </div>
      {run.findings.length > 0 && (
        <div>
          <h3>Findings</h3>
          <ul>
            {run.findings.map((finding) => (
              <li key={finding.text}>
                {finding.text}{" "}
                <span className="source-links">
                  {finding.evidence_ids
                    // Two fields of one record need only one link.
                    .filter((id, i, all) => all.findIndex((x) => sources.get(x) === sources.get(id)) === i)
                    .map((id) => (
                      <a key={id} href={`#${id}`}>
                        {sources.get(id)}
                      </a>
                    ))}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
      {run.gaps.length > 0 && (
        <div className="notice notice-warning">
          <h3>Missing or conflicting information</h3>
          <ul>
            {run.gaps.map((gap) => (
              <li key={gap.description}>{gap.description}</li>
            ))}
          </ul>
        </div>
      )}
      {run.conditions.length > 0 && (
        <div>
          <h3>Conditions for a carrier-delay ticket</h3>
          <ul className="conditions">
            {run.conditions.map((condition) => (
              <li key={condition.text}>
                <strong>{condition.met ? "Met" : "Not met"}:</strong> {condition.text}
              </li>
            ))}
          </ul>
        </div>
      )}
      {run.evidence.length > 0 && (
        <div>
          <h3>Evidence</h3>
          <div className="evidence-list">
            {run.evidence.map((item) => (
              <EvidenceItem key={item.evidence_id} item={item} />
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

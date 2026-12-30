"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { submit } from "@/lib/submit";

import { RuleForm, type RuleSection } from "./rule-form";

const withdrawWarning =
  "Withdraw this version? Search will stop using it, and no other version will take its place.";

export function VersionActions(props: {
  policyId: string;
  version: number;
  canPublish: boolean;
  // Only for a policy that decides about tickets.
  ruleSections?: RuleSection[];
}) {
  const router = useRouter();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string>();

  async function run(action: "publish" | "withdraw", rules?: Record<string, unknown>) {
    if (action === "withdraw" && !window.confirm(withdrawWarning)) return;
    setPending(true);
    setError(undefined);
    const path = `/api/documents/${props.policyId}/versions/${props.version}/${action}`;
    const result = await submit(path, rules && { rule_parameters: rules });
    if (result.ok) router.refresh();
    else setError(result.error.message);
    setPending(false);
  }

  return (
    <div>
      {props.canPublish && (
        <p className="muted">
          Check the text and dates before publishing. A published version cannot be edited.
        </p>
      )}
      {props.canPublish && props.ruleSections && (
        <RuleForm
          policyId={props.policyId}
          sections={props.ruleSections}
          pending={pending}
          onPublish={(values) => run("publish", values)}
        />
      )}
      <div className="actions">
        {props.canPublish && !props.ruleSections && (
          <button type="button" className="button" disabled={pending} onClick={() => run("publish")}>
            Publish
          </button>
        )}
        <button
          type="button"
          className="button button-secondary"
          disabled={pending}
          onClick={() => run("withdraw")}
        >
          Withdraw
        </button>
      </div>
      {error && (
        <p role="alert" className="field-error">
          {error}
        </p>
      )}
    </div>
  );
}

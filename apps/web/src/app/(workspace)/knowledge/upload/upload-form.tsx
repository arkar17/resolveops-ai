"use client";

import { useRouter } from "next/navigation";
import { type FormEvent, useState } from "react";

import type { components } from "@/lib/api-types";
import { submit } from "@/lib/submit";

const fieldMessages: Record<string, string> = {
  policy_id: "Use capital letters, numbers and single hyphens for the policy ID, such as POL-DELAY.",
  title: "Enter a title of up to 200 characters.",
  first_day: "Enter the first day in force.",
  last_day: "Enter a valid last day, or leave it empty.",
  audience: "Choose who can read this document.",
};

export function UploadForm(props: {
  timezone: string;
  audiences: [string, string][];
  existing?: { policyId: string; title: string };
}) {
  const { existing } = props;
  const router = useRouter();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string>();
  const [duplicate, setDuplicate] = useState<components["schemas"]["UploadOut"]>();

  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    if (!form.get("last_day")) form.delete("last_day");
    setPending(true);
    setError(undefined);
    setDuplicate(undefined);
    const result = await submit<components["schemas"]["UploadOut"]>("/api/documents", form);
    if (result.ok && !result.data.already_exists) {
      router.push(`/knowledge/${result.data.policy_id}/versions/${result.data.version}`);
      return;
    }
    if (result.ok) setDuplicate(result.data);
    else {
      const field = result.error.fields?.[0]?.field;
      setError((field && fieldMessages[field]) ?? result.error.message);
    }
    setPending(false);
  }

  return (
    <form className="form" onSubmit={upload}>
      <label htmlFor="file">File</label>
      <input
        id="file"
        name="file"
        type="file"
        accept=".md,.markdown,.txt"
        required
        aria-describedby="file-help"
      />
      <p id="file-help" className="muted small">
        Markdown or plain text in UTF-8, up to 256 KiB. Use fictional content only.
      </p>
      <label htmlFor="policy_id">Policy ID</label>
      <input
        id="policy_id"
        name="policy_id"
        required
        maxLength={40}
        autoComplete="off"
        defaultValue={existing?.policyId}
        readOnly={Boolean(existing)}
        aria-describedby="id-help"
      />
      <p id="id-help" className="muted small">
        For example, POL-DELAY. Every version of a policy has the same ID.
      </p>
      <label htmlFor="title">Title</label>
      <input id="title" name="title" required maxLength={200} defaultValue={existing?.title} />
      <label htmlFor="first_day">First day in force</label>
      <input id="first_day" name="first_day" type="date" required aria-describedby="date-help" />
      <p id="date-help" className="muted small">
        Starts at midnight in {props.timezone}. If an earlier version has no last day, publishing
        this one ends it.
      </p>
      <label htmlFor="last_day">Last day in force (optional)</label>
      <input id="last_day" name="last_day" type="date" />
      {!existing && (
        <>
          <label htmlFor="audience">Who can read it</label>
          <select id="audience" name="audience" required defaultValue="" aria-describedby="who-help">
            <option value="" disabled>
              Choose readers
            </option>
            {props.audiences.map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
          <p id="who-help" className="muted small">
            This applies to every version and cannot be changed later.
          </p>
        </>
      )}
      {error && (
        <p role="alert" className="field-error">
          {error}
        </p>
      )}
      {duplicate && (
        <p role="status" className="notice notice-warning">
          This text was already uploaded with the same first day, as{" "}
          <a href={`/knowledge/${duplicate.policy_id}/versions/${duplicate.version}`}>
            version {duplicate.version}
          </a>
          . Nothing was changed.
        </p>
      )}
      <button type="submit" className="button" disabled={pending}>
        {pending ? "Uploading…" : "Upload as draft"}
      </button>
    </form>
  );
}

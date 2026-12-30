"use client";

import { useRef, useState } from "react";

import type { components } from "@/lib/api-types";
import { load } from "@/lib/submit";

type Draft = components["schemas"]["ReplyDraftOut"];

/** The text lives only in this page. It is never sent to the API. */
export function ReplyDraft({ caseId }: { caseId: string }) {
  const [pending, setPending] = useState(false);
  const [draft, setDraft] = useState<Draft>();
  const [text, setText] = useState("");
  const [message, setMessage] = useState<{ text: string; error: boolean }>();
  const field = useRef<HTMLTextAreaElement>(null);

  async function write() {
    const changed = draft !== undefined && text !== draft.text;
    if (changed && !window.confirm("Replace your edited text with a new draft?")) return;
    setPending(true);
    setMessage(undefined);
    const result = await load<Draft>(`/api/cases/${caseId}/reply-draft`);
    if (result.ok) {
      setDraft(result.data);
      setText(result.data.text);
    } else {
      setMessage({ text: result.error.message, error: true });
    }
    setPending(false);
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setMessage({ text: "Copied.", error: false });
    } catch {
      field.current?.select();
      setMessage({ text: "The browser did not allow it. Copy the selected text.", error: true });
    }
  }

  return (
    <div className="form reply">
      <p className="muted small">
        Fixed sentences from the verified records. No AI model writes them. Nothing is sent, and
        your changes are not saved.
      </p>
      {draft && (
        <>
          <label htmlFor="reply">Reply to the customer</label>
          <textarea
            id="reply"
            ref={field}
            rows={14}
            value={text}
            onChange={(event) => {
              setText(event.target.value);
              setMessage(undefined);
            }}
          />
          <p className="muted small">
            Based on {draft.sources.join(", ")}. Check the text before you use it.
          </p>
        </>
      )}
      <div className="actions">
        {draft && (
          <button type="button" className="button" onClick={copy}>
            Copy text
          </button>
        )}
        <button
          type="button"
          className={draft ? "button button-plain" : "button"}
          disabled={pending}
          onClick={write}
        >
          {pending ? "Writing…" : draft ? "Start again" : "Write reply draft"}
        </button>
      </div>
      <p role={message?.error ? "alert" : "status"} className={message?.error ? "field-error" : ""}>
        {message?.text}
      </p>
    </div>
  );
}

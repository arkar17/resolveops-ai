"use client";

import { useRouter } from "next/navigation";
import { type FormEvent, useState } from "react";

import type { Answer, SearchMethod } from "@/lib/api";
import { METHOD_LABELS } from "@/lib/format";
import { submit } from "@/lib/submit";

export function AskForm({
  methods,
  defaultMethod,
  demoQuestions,
}: {
  methods: SearchMethod[];
  defaultMethod: SearchMethod;
  demoQuestions: string[];
}) {
  const router = useRouter();
  const [question, setQuestion] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string>();

  async function ask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const method = new FormData(event.currentTarget).get("method");
    setPending(true);
    setError(undefined);
    const result = await submit<Answer>("/api/answers", { question, method });
    if (result.ok) {
      router.push(`/ask/${result.data.answer_id}`);
      return;
    }
    setError(
      result.error.code === "invalid_request"
        ? "Enter one question of up to 300 characters."
        : result.error.message,
    );
    setPending(false);
  }

  return (
    <form className="form" onSubmit={ask}>
      <label htmlFor="question">Policy question</label>
      <input
        id="question"
        required
        maxLength={300}
        autoComplete="off"
        value={question}
        onChange={(event) => setQuestion(event.target.value)}
        aria-describedby="question-help"
      />
      <p id="question-help" className="muted small">
        Ask about company policy only. Order, payment and delivery records cannot be checked here. Do
        not enter names, addresses or payment details.
      </p>
      {demoQuestions.length > 0 && (
        <fieldset className="demo-questions">
          <legend>Demo questions</legend>
          {demoQuestions.map((item) => (
            <button
              key={item}
              type="button"
              className="button button-plain"
              onClick={() => setQuestion(item)}
            >
              {item}
            </button>
          ))}
        </fieldset>
      )}
      <label htmlFor="method">How to find policy passages</label>
      <select id="method" name="method" defaultValue={defaultMethod}>
        {methods.map((item) => (
          <option key={item} value={item}>
            {METHOD_LABELS[item]}
          </option>
        ))}
      </select>
      <button type="submit" className="button" disabled={pending}>
        {pending ? "Checking policies…" : "Ask"}
      </button>
      <p role="status" className="muted small">
        {pending && "Searching the policies and checking the answer. This can take up to 30 seconds."}
      </p>
      {error && (
        <p role="alert" className="field-error">
          {error}
        </p>
      )}
    </form>
  );
}

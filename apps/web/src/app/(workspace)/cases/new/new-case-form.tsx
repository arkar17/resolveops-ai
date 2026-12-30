"use client";

import { useRouter } from "next/navigation";
import { type FormEvent, useState } from "react";

import type { components } from "@/lib/api-types";
import { submit } from "@/lib/submit";

export function NewCaseForm() {
  const router = useRouter();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string>();

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setPending(true);
    setError(undefined);
    const result = await submit<components["schemas"]["CaseOut"]>("/api/cases", {
      order_id: form.get("order_id"),
      customer_question: form.get("customer_question"),
    });
    if (result.ok) {
      router.push(`/cases/${result.data.case_id}`);
      return;
    }
    const fields = result.error.fields?.map((field) => field.field) ?? [];
    setError(
      fields.includes("order_id")
        ? "Enter an order number such as NS-1001."
        : fields.includes("customer_question")
          ? "Enter the customer's question, up to 2,000 characters."
          : result.error.message,
    );
    setPending(false);
  }

  return (
    <form className="form" onSubmit={create}>
      <label htmlFor="order_id">Order number</label>
      <input id="order_id" name="order_id" required autoComplete="off" aria-describedby="order-help" />
      <p id="order-help" className="muted small">
        For example, NS-1001. The order must exist in your organization.
      </p>
      <label htmlFor="customer_question">Customer question</label>
      <textarea
        id="customer_question"
        name="customer_question"
        required
        maxLength={2000}
        rows={5}
        aria-describedby="question-help"
      />
      <p id="question-help" className="muted small">
        Use fictional text only. Do not enter names, addresses or payment details.
      </p>
      {error && (
        <p role="alert" className="field-error">
          {error}
        </p>
      )}
      <button type="submit" className="button" disabled={pending}>
        {pending ? "Creating…" : "Create case"}
      </button>
    </form>
  );
}

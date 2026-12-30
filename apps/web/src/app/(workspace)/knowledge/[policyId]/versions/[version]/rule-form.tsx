"use client";

import type { FormEvent } from "react";

export type RuleSection = { section: string; heading: string | null };

const permissions = [
  ["conflict_ticket_allowed", "Record-conflict tickets are allowed"],
  ["conflict_ticket_during_hold", "Also allowed while a payment holds the order"],
  ["conflict_ticket_when_cancelled", "Also allowed for a cancelled order"],
] as const;
const delaySections = [
  ["counting", "Counting business days", true],
  ["threshold", "Number of business days", true],
  ["conflict", "Record conflicts", false],
  ["possession", "When a carrier has the parcel", false],
  ["cancelled", "Cancelled orders", false],
  ["duplicates", "One open ticket for each type", false],
] as const;
const holdSections = [
  ["release", "Release after payment", true],
  ["tickets", "Tickets during a hold", true],
] as const;
const ticketTypes = [
  ["carrier_delay", "Carrier-delay tickets are forbidden during a hold"],
  ["record_conflict", "Record-conflict tickets are forbidden during a hold"],
] as const;

/** An admin reads the text and enters what it says. Code uses only these values. */
export function RuleForm(props: {
  policyId: string;
  sections: RuleSection[];
  pending: boolean;
  onPublish: (values: Record<string, unknown>) => void;
}) {
  const isDelay = props.policyId === "POL-DELAY";
  const topics = isDelay ? delaySections : holdSections;

  function publish(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const sections = Object.fromEntries(
      topics.map(([name]) => [name, form.get(name)]).filter(([, section]) => section),
    );
    props.onPublish(
      isDelay
        ? {
            delay_threshold_business_days: Number(form.get("days")),
            ...Object.fromEntries(permissions.map(([name]) => [name, form.has(name)])),
            sections,
          }
        : { blocked_ticket_types: form.getAll("blocked"), sections },
    );
  }

  return (
    <form className="form" onSubmit={publish}>
      <h2>Rule values</h2>
      <p className="muted">
        This policy decides about tickets. Code does not read rules out of the text, so enter
        exactly what the text says. Leave a box empty if the text does not explicitly say it.
      </p>
      {isDelay ? (
        <>
          <label htmlFor="days">Complete business days before a carrier-delay ticket</label>
          <input id="days" name="days" type="number" min={0} max={365} required />
          {permissions.map(([name, label]) => (
            <label key={name} className="check">
              <input type="checkbox" name={name} /> {label}
            </label>
          ))}
        </>
      ) : (
        ticketTypes.map(([type, label]) => (
          <label key={type} className="check">
            <input type="checkbox" name="blocked" value={type} /> {label}
          </label>
        ))
      )}
      <fieldset>
        <legend>Which section says it?</legend>
        {topics.map(([name, label, required]) => (
          <div key={name}>
            <label htmlFor={`section-${name}`}>{label}</label>
            <select id={`section-${name}`} name={name} required={required} defaultValue="">
              <option value="">{required ? "Choose a section" : "Not in this policy"}</option>
              {props.sections.map(({ section, heading }) => (
                <option key={section} value={section}>
                  {heading ?? `Passage ${section}`}
                </option>
              ))}
            </select>
          </div>
        ))}
      </fieldset>
      <button type="submit" className="button" disabled={props.pending}>
        Confirm values and publish
      </button>
    </form>
  );
}

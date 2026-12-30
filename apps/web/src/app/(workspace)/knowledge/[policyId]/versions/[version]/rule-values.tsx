const labels: Record<string, string> = {
  delay_threshold_business_days: "Business days before a carrier-delay ticket",
  conflict_ticket_allowed: "Record-conflict tickets",
  conflict_ticket_during_hold: "Record-conflict tickets during a payment hold",
  conflict_ticket_when_cancelled: "Record-conflict tickets for a cancelled order",
  blocked_ticket_types: "Forbidden during a payment hold",
};

function show(value: unknown): string {
  if (typeof value === "boolean") return value ? "allowed" : "not allowed";
  if (Array.isArray(value)) return value.join(", ").replaceAll("_", " ") || "nothing";
  return String(value);
}

/** The values that code uses, so that anyone can compare them with the text. */
export function RuleValues({ values }: { values: Record<string, unknown> | null }) {
  if (!values) return "None confirmed, so this version permits no ticket.";
  return (
    <ul className="rule-values">
      {Object.entries(labels)
        .filter(([name]) => name in values)
        .map(([name, label]) => (
          <li key={name}>
            {label}: <strong>{show(values[name])}</strong>
          </li>
        ))}
    </ul>
  );
}

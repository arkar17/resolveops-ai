import type { Case } from "@/lib/api";
import { statusLabels } from "@/lib/format";

export function StatusBadge({ status }: { status: Case["status"] }) {
  return <span className={`badge badge-${status}`}>{statusLabels[status]}</span>;
}

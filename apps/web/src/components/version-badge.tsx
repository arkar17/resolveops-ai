import type { VersionSummary } from "@/lib/api";
import { versionLabel } from "@/lib/format";

export function VersionBadge({ version }: { version: VersionSummary }) {
  const label = versionLabel(version);
  return <span className={`badge badge-${label.toLowerCase().replace(" ", "-")}`}>{label}</span>;
}

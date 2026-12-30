import type { Metadata } from "next";
import Link from "next/link";

import { VersionBadge } from "@/components/version-badge";
import { getDocument, getMe } from "@/lib/api";
import { audienceLabels, formatEffectiveDates, systemActor } from "@/lib/format";

export const metadata: Metadata = { title: "Policy" };

export default async function PolicyPage({ params }: PageProps<"/knowledge/[policyId]">) {
  const { policyId } = await params;
  const [me, document] = await Promise.all([getMe(), getDocument(policyId)]);
  const current = document.versions.find((v) => v.in_force);
  return (
    <>
      <p>
        <Link href="/knowledge">Back to knowledge</Link>
      </p>
      <div className="page-heading">
        <h1>{(current ?? document.versions[0])?.title}</h1>
        {me.permissions.includes("document.manage") && (
          <Link className="button" href={`/knowledge/upload?policy=${document.policy_id}`}>
            Upload new version
          </Link>
        )}
      </div>
      <p className="muted">
        <span className="identifier">{document.policy_id}</span> · Readers:{" "}
        {audienceLabels[document.audience]}
      </p>
      {!current && (
        <p className="notice notice-warning">
          No version is in force today, so search does not use this policy.
        </p>
      )}
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              <th scope="col">Version</th>
              <th scope="col">Status</th>
              <th scope="col">Dates in force</th>
              <th scope="col">Ingestion</th>
              <th scope="col">Uploaded by</th>
            </tr>
          </thead>
          <tbody>
            {document.versions.map((version) => (
              <tr key={version.version}>
                <th scope="row">
                  <Link href={`/knowledge/${document.policy_id}/versions/${version.version}`}>
                    Version {version.version}
                  </Link>
                </th>
                <td>
                  <VersionBadge version={version} />
                </td>
                <td className="nowrap">{formatEffectiveDates(version, me.organization.timezone)}</td>
                <td>
                  {version.ingestion_status === "ready"
                    ? `Ready, ${version.passage_count} passages`
                    : "Failed"}
                </td>
                <td>{version.uploaded_by_name ?? systemActor}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

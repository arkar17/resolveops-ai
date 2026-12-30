import type { Metadata } from "next";
import Link from "next/link";

import { PAGE_SIZE, Pagination } from "@/components/pagination";
import { SearchForm } from "@/components/search-form";
import { VersionBadge } from "@/components/version-badge";
import { getDocuments, getMe } from "@/lib/api";
import { audienceLabels, formatEffectiveDates, pageNumber } from "@/lib/format";

export const metadata: Metadata = { title: "Knowledge" };

export default async function KnowledgePage({ searchParams }: PageProps<"/knowledge">) {
  const page = pageNumber((await searchParams).page);
  const [me, documents] = await Promise.all([
    getMe(),
    getDocuments(PAGE_SIZE, (page - 1) * PAGE_SIZE),
  ]);
  const canManage = me.permissions.includes("document.manage");
  return (
    <>
      <div className="page-heading">
        <h1>Knowledge</h1>
        {canManage && (
          <Link className="button" href="/knowledge/upload">
            Upload document
          </Link>
        )}
      </div>
      <SearchForm />
      {documents.items.length === 0 ? (
        <p className="empty">
          {documents.total > 0
            ? "There are no documents on this page."
            : canManage
              ? "There are no policy documents yet. Upload the first one."
              : "There are no policy documents that you can read yet."}
        </p>
      ) : (
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th scope="col">Policy</th>
                <th scope="col">Version</th>
                <th scope="col">Status</th>
                <th scope="col">Dates in force</th>
                <th scope="col">Readers</th>
              </tr>
            </thead>
            <tbody>
              {documents.items.map((document) => {
                // The version in force matters most. Without one, show the newest.
                const shown = document.versions.find((v) => v.in_force) ?? document.versions[0];
                if (!shown) return null;
                return (
                  <tr key={document.policy_id}>
                    <td>
                      <Link href={`/knowledge/${document.policy_id}`}>{shown.title}</Link>
                      <div className="identifier muted">{document.policy_id}</div>
                    </td>
                    <td className="nowrap">
                      {shown.version}
                      <span className="muted"> of {document.versions.length}</span>
                    </td>
                    <td>
                      <VersionBadge version={shown} />
                    </td>
                    <td className="nowrap">{formatEffectiveDates(shown, me.organization.timezone)}</td>
                    <td>{audienceLabels[document.audience]}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <Pagination path="/knowledge" page={page} total={documents.total} />
    </>
  );
}

import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";

import { VersionBadge } from "@/components/version-badge";
import { getDocumentVersion, getMe } from "@/lib/api";
import { audienceLabels, formatEffectiveDates, formatTime, systemActor } from "@/lib/format";

import { RuleValues } from "./rule-values";
import { SourceText } from "./source-text";
import { VersionActions } from "./version-actions";

export const metadata: Metadata = { title: "Policy version" };

export default async function VersionPage({
  params,
  searchParams,
}: PageProps<"/knowledge/[policyId]/versions/[version]">) {
  const { policyId, version } = await params;
  if (!/^[1-9]\d{0,5}$/.test(version)) notFound();
  const [me, item, query] = await Promise.all([
    getMe(),
    getDocumentVersion(policyId, Number(version)),
    searchParams,
  ]);
  const { timezone } = me.organization;
  const selected = item.passages.find((passage) => passage.section === query.passage);
  return (
    <>
      <p>
        <Link href={`/knowledge/${item.policy_id}`}>All versions of {item.policy_id}</Link>
      </p>
      <div className="page-heading">
        <h1>
          {item.title}, version {item.version}
        </h1>
        <VersionBadge version={item} />
      </div>
      {item.ingestion_message && (
        <p className="notice notice-warning">
          <strong>Ingestion failed.</strong> {item.ingestion_message} Correct the file and upload it
          again.
        </p>
      )}
      {query.passage && !selected && (
        <p className="notice notice-warning">This version has no such passage.</p>
      )}
      {me.permissions.includes("document.manage") && item.status !== "withdrawn" && (
        <VersionActions
          policyId={item.policy_id}
          version={item.version}
          canPublish={item.status === "draft" && item.ingestion_status === "ready"}
          ruleSections={
            item.decides_about_tickets
              ? item.passages.map(({ section, heading }) => ({ section, heading }))
              : undefined
          }
        />
      )}
      <div className="case-layout">
        <section>
          <h2>Source text</h2>
          <SourceText
            source={item.source_text}
            passages={item.passages}
            selected={selected?.section}
          />
        </section>
        <section className="facts" aria-labelledby="facts-heading">
          <h2 id="facts-heading">Version details</h2>
          <dl>
            {selected && (
              <>
                <dt>Highlighted passage</dt>
                <dd className="identifier">{selected.passage_id}</dd>
              </>
            )}
            <dt>Dates in force</dt>
            <dd>{formatEffectiveDates(item, timezone)}</dd>
            <dt>Readers</dt>
            <dd>{audienceLabels[item.audience]}</dd>
            <dt>Ingestion</dt>
            <dd>
              {item.ingestion_status === "ready"
                ? `Ready, ${item.passage_count} passages`
                : "Failed"}
            </dd>
            <dt>Uploaded by</dt>
            <dd>{item.uploaded_by_name ?? systemActor}</dd>
            <dt>Uploaded</dt>
            <dd>{formatTime(item.uploaded_at, timezone)}</dd>
            {item.published_at && (
              <>
                <dt>Published</dt>
                <dd>{formatTime(item.published_at, timezone)}</dd>
              </>
            )}
            {item.withdrawn_at && (
              <>
                <dt>Withdrawn</dt>
                <dd>{formatTime(item.withdrawn_at, timezone)}</dd>
              </>
            )}
            {item.decides_about_tickets && item.status !== "draft" && (
              <>
                <dt>Rule values for tickets</dt>
                <dd>
                  <RuleValues values={item.rule_parameters} />
                </dd>
              </>
            )}
            <dt>Chunking</dt>
            <dd className="identifier">{item.chunker}</dd>
            <dt>Source hash</dt>
            <dd className="identifier">{item.source_hash}</dd>
          </dl>
        </section>
      </div>
    </>
  );
}

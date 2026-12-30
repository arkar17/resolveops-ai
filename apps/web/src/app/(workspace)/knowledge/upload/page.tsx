import type { Metadata } from "next";
import Link from "next/link";

import { getDocument, getMe } from "@/lib/api";
import { audienceLabels } from "@/lib/format";

import { UploadForm } from "./upload-form";

export const metadata: Metadata = { title: "Upload document" };

export default async function UploadPage({ searchParams }: PageProps<"/knowledge/upload">) {
  const { policy } = await searchParams;
  const me = await getMe();
  if (!me.permissions.includes("document.manage")) {
    return (
      <>
        <h1>Upload document</h1>
        <p>Only admins can upload policy documents.</p>
      </>
    );
  }
  const document = typeof policy === "string" ? await getDocument(policy) : undefined;
  return (
    <>
      <p>
        <Link href="/knowledge">Back to knowledge</Link>
      </p>
      <h1>{document ? "Upload new version" : "Upload document"}</h1>
      <UploadForm
        timezone={me.organization.timezone}
        audiences={Object.entries(audienceLabels)}
        existing={
          document && { policyId: document.policy_id, title: document.versions[0]?.title ?? "" }
        }
      />
    </>
  );
}

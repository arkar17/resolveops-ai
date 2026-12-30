import type { Metadata } from "next";
import Link from "next/link";

import { getMe } from "@/lib/api";

import { NewCaseForm } from "./new-case-form";

export const metadata: Metadata = { title: "New case" };

export default async function NewCasePage() {
  const me = await getMe();
  return (
    <>
      <p>
        <Link href="/cases">Back to cases</Link>
      </p>
      <h1>New case</h1>
      {me.permissions.includes("case.create") ? (
        <NewCaseForm />
      ) : (
        <p>Only support agents can create cases.</p>
      )}
    </>
  );
}

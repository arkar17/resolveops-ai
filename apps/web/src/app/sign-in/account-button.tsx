"use client";

import { useState } from "react";

import { submit } from "@/lib/submit";

export function AccountButton({ userId, name, role }: { userId: string; name: string; role: string }) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string>();

  async function signIn() {
    setPending(true);
    const result = await submit("/api/dev-auth/sign-in", { user_id: userId });
    if (result.ok) {
      // A full load, so nothing from a previous account stays in the router cache.
      // eslint-disable-next-line @next/next/no-location-assign-relative-destination
      window.location.assign("/cases");
    } else {
      setError(result.error.message);
      setPending(false);
    }
  }

  return (
    <>
      <button type="button" className="account" onClick={signIn} disabled={pending}>
        <span>{name}</span>
        <span className="muted">{pending ? "Signing in…" : role}</span>
      </button>
      {error && (
        <p role="alert" className="field-error">
          {error}
        </p>
      )}
    </>
  );
}

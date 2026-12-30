"use client";

import { useState } from "react";

import { submit } from "@/lib/submit";

export function SignOutButton() {
  const [failed, setFailed] = useState(false);

  async function signOut() {
    const result = await submit("/api/sign-out");
    if (result.ok || result.error.code === "not_authenticated") {
      // A full load, so nothing from this account stays in the router cache.
      // eslint-disable-next-line @next/next/no-location-assign-relative-destination
      window.location.assign("/sign-in");
    } else {
      setFailed(true);
    }
  }

  return (
    <>
      <button type="button" className="link-button" onClick={signOut}>
        Sign out
      </button>
      {failed && <p role="alert">Sign-out failed. Try again.</p>}
    </>
  );
}

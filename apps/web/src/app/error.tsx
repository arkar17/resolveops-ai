"use client";

import { ErrorMessage } from "@/components/error-message";

export default function RootError() {
  return (
    <main className="standalone">
      <ErrorMessage />
    </main>
  );
}

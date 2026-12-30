import type { Metadata } from "next";

import { getDevAccounts } from "@/lib/api";
import { roleLabels } from "@/lib/format";

import { AccountButton } from "./account-button";

export const metadata: Metadata = { title: "Sign in" };

export default async function SignInPage() {
  const accounts = await getDevAccounts();
  if (!accounts) {
    return (
      <main className="standalone">
        <h1>Sign-in is not available</h1>
        <p>Development sign-in is switched off, and no other sign-in method exists yet.</p>
      </main>
    );
  }
  const organizations = [...new Set(accounts.map((account) => account.organization_name))];
  return (
    <main className="standalone">
      <p className="brand">ResolveOps</p>
      <h1>Choose a development account</h1>
      <p className="notice notice-warning">
        <strong>Development sign-in.</strong> There are no passwords. Every person and company here
        is fictional.
      </p>
      {organizations.map((organization) => (
        <section key={organization} aria-label={organization}>
          <h2>{organization}</h2>
          <ul className="accounts">
            {accounts
              .filter((account) => account.organization_name === organization)
              .map((account) => (
                <li key={account.user_id}>
                  <AccountButton
                    userId={account.user_id}
                    name={account.display_name}
                    role={roleLabels[account.role]}
                  />
                </li>
              ))}
          </ul>
        </section>
      ))}
    </main>
  );
}

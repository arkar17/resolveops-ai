import type { ReactNode } from "react";

import { NavLink } from "@/components/nav-link";
import { SignOutButton } from "@/components/sign-out-button";
import { getMe } from "@/lib/api";
import { roleLabels } from "@/lib/format";

export default async function WorkspaceLayout({ children }: { children: ReactNode }) {
  const me = await getMe();
  return (
    <div className="workspace">
      <a className="skip-link" href="#content">
        Skip to content
      </a>
      <header className="sidebar">
        <p className="brand">ResolveOps</p>
        <p className="organization">{me.organization.name}</p>
        <nav aria-label="Main">
          <NavLink href="/cases">Cases</NavLink>
          <NavLink href="/approvals">Approvals</NavLink>
          <NavLink href="/ask">Ask</NavLink>
          <NavLink href="/knowledge">Knowledge</NavLink>
          {/* Only a convenience. The API makes the real access decision. */}
          {me.permissions.includes("audit.view_organization") && (
            <NavLink href="/audit">Audit trail</NavLink>
          )}
        </nav>
        <div className="account-summary">
          <p>{me.display_name}</p>
          <p className="muted">{roleLabels[me.role]}</p>
          <SignOutButton />
          <p className="muted small">Development mode. Fictional data.</p>
        </div>
      </header>
      <main id="content">{children}</main>
    </div>
  );
}

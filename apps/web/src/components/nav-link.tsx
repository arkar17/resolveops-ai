"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

export function NavLink({ href, children }: { href: "/cases" | "/approvals" | "/ask" | "/knowledge" | "/audit"; children: ReactNode }) {
  const current = usePathname().startsWith(href);
  return (
    <Link href={href} aria-current={current ? "page" : undefined}>
      {children}
    </Link>
  );
}

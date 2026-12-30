import type { Metadata } from "next";
import Link from "next/link";

import { PAGE_SIZE, Pagination } from "@/components/pagination";
import { StatusBadge } from "@/components/status-badge";
import { getCases, getMe } from "@/lib/api";
import { formatTime, pageNumber } from "@/lib/format";

export const metadata: Metadata = { title: "Cases" };

export default async function CasesPage({ searchParams }: PageProps<"/cases">) {
  const page = pageNumber((await searchParams).page);
  const [me, cases] = await Promise.all([getMe(), getCases(PAGE_SIZE, (page - 1) * PAGE_SIZE)]);
  const canCreate = me.permissions.includes("case.create");
  return (
    <>
      <div className="page-heading">
        <h1>Cases</h1>
        {canCreate && (
          <Link className="button" href="/cases/new">
            New case
          </Link>
        )}
      </div>
      {cases.items.length === 0 ? (
        <p className="empty">
          {cases.total > 0
            ? "There are no cases on this page."
            : canCreate
              ? "There are no cases yet. Create one when a customer asks about an order."
              : "There are no cases yet. A support agent can create one."}
        </p>
      ) : (
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th scope="col">Order</th>
                <th scope="col">Customer question</th>
                <th scope="col">Status</th>
                <th scope="col">Assigned to</th>
                <th scope="col">Created</th>
              </tr>
            </thead>
            <tbody>
              {cases.items.map((item) => (
                <tr key={item.case_id}>
                  <th scope="row">
                    <Link href={`/cases/${item.case_id}`}>{item.order_id}</Link>
                  </th>
                  <td className="question">{item.customer_question}</td>
                  <td>
                    <StatusBadge status={item.status} />
                  </td>
                  <td>{item.assigned_to_name ?? "Nobody"}</td>
                  <td className="nowrap">{formatTime(item.created_at, me.organization.timezone)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <Pagination path="/cases" page={page} total={cases.total} />
      <p className="muted small">Times are shown in {me.organization.timezone}.</p>
    </>
  );
}

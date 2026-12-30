import type { Metadata } from "next";
import Link from "next/link";

import { PAGE_SIZE, Pagination } from "@/components/pagination";
import { getMe, getProposals } from "@/lib/api";
import {
  formatTime,
  investigationTypeLabels,
  pageNumber,
  proposalLabels,
} from "@/lib/format";

export const metadata: Metadata = { title: "Approvals" };

export default async function ApprovalsPage({ searchParams }: PageProps<"/approvals">) {
  const page = pageNumber((await searchParams).page);
  const [me, proposals] = await Promise.all([
    getMe(),
    getProposals(PAGE_SIZE, (page - 1) * PAGE_SIZE),
  ]);
  const { timezone } = me.organization;
  return (
    <>
      <h1>Approvals</h1>
      <p className="muted">
        A support agent proposes a ticket. A different person with the Reviewer role decides.
      </p>
      {proposals.items.length === 0 ? (
        <p className="empty">There are no ticket proposals on this page.</p>
      ) : (
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th scope="col">Order</th>
                <th scope="col">Ticket type</th>
                <th scope="col">Status</th>
                <th scope="col">Proposed by</th>
                <th scope="col">Expires</th>
              </tr>
            </thead>
            <tbody>
              {proposals.items.map((item) => (
                <tr key={item.proposal_id}>
                  <th scope="row">
                    <Link href={`/approvals/${item.proposal_id}`}>{item.order_id}</Link>
                  </th>
                  <td>{investigationTypeLabels[item.investigation_type]}</td>
                  <td>
                    <span className={`badge badge-${item.status}`}>
                      {proposalLabels[item.status]}
                    </span>
                  </td>
                  <td>{item.proposed_by_name}</td>
                  <td className="nowrap">
                    {item.status === "pending" ? formatTime(item.expires_at, timezone) : "–"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <Pagination path="/approvals" page={page} total={proposals.total} />
      <p className="muted small">Times are shown in {timezone}.</p>
    </>
  );
}

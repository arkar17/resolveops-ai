import type { Metadata } from "next";
import Link from "next/link";

import { PAGE_SIZE, Pagination } from "@/components/pagination";
import { getMe, getOrganizationEvents } from "@/lib/api";
import { actorLabel, eventLabel, formatTime, pageNumber } from "@/lib/format";

export const metadata: Metadata = { title: "Audit trail" };

export default async function AuditPage({ searchParams }: PageProps<"/audit">) {
  const me = await getMe();
  if (!me.permissions.includes("audit.view_organization")) {
    return (
      <>
        <h1>Audit trail</h1>
        <p>Only admins can view the whole audit trail. Each case shows its own activity.</p>
      </>
    );
  }
  const page = pageNumber((await searchParams).page);
  const events = await getOrganizationEvents(PAGE_SIZE, (page - 1) * PAGE_SIZE);
  return (
    <>
      <h1>Audit trail</h1>
      {events.items.length === 0 ? (
        <p className="empty">There are no events on this page.</p>
      ) : (
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th scope="col">Time</th>
                <th scope="col">Event</th>
                <th scope="col">Actor</th>
                <th scope="col">Resource</th>
                <th scope="col">Request</th>
              </tr>
            </thead>
            <tbody>
              {events.items.map((event) => (
                <tr key={event.event_id}>
                  <td className="nowrap">{formatTime(event.occurred_at, me.organization.timezone)}</td>
                  <th scope="row">{eventLabel(event)}</th>
                  <td>{actorLabel(event)}</td>
                  <td className="identifier">
                    {event.case_id ? (
                      <Link href={`/cases/${event.case_id}`}>{event.case_id}</Link>
                    ) : event.target_type === "policy_version" ? (
                      <Link href={`/knowledge/${event.target_id.replace("@", "/versions/")}`}>
                        {event.target_id}
                      </Link>
                    ) : (
                      event.target_id
                    )}
                  </td>
                  <td className="identifier">{event.request_id ?? "None"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <Pagination path="/audit" page={page} total={events.total} />
      <p className="muted small">
        Times are shown in {me.organization.timezone}. The request ID finds the same work in the
        technical logs.
      </p>
    </>
  );
}

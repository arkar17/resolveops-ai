import type { Metadata } from "next";
import Link from "next/link";

import { DecisionForm } from "@/components/case-actions";
import { InvestigationResult } from "@/components/investigation-result";
import { ProposalFacts } from "@/components/proposal-facts";
import { getMe, getProposal } from "@/lib/api";

export const metadata: Metadata = { title: "Ticket proposal" };

export default async function ProposalPage({ params }: PageProps<"/approvals/[proposalId]">) {
  const { proposalId } = await params;
  const [me, proposal] = await Promise.all([getMe(), getProposal(proposalId)]);
  const { timezone } = me.organization;
  const own = proposal.proposed_by === me.user_id;
  // Only what to show. The API makes the real decision.
  const canDecide = me.permissions.includes("proposal.decide") && !own;
  return (
    <>
      <p>
        <Link href="/approvals">Back to approvals</Link>
      </p>
      <h1>Proposal for order {proposal.order_id}</h1>
      <div className="case-layout">
        <div>
          <section>
            <h2>Evidence at the time of the investigation</h2>
            <InvestigationResult investigation={proposal.investigation} timeZone={timezone} />
          </section>
          {proposal.status === "pending" && (
            <section>
              <h2>Decision</h2>
              {canDecide ? (
                <DecisionForm
                  proposalId={proposal.proposal_id}
                  payloadHash={proposal.payload_hash}
                />
              ) : (
                <p className="notice">
                  {own
                    ? "You proposed this ticket, so another person must decide."
                    : "Only a person with the Reviewer role can decide."}
                </p>
              )}
            </section>
          )}
        </div>
        <section className="facts" aria-labelledby="proposal-heading">
          <h2 id="proposal-heading">Proposed ticket</h2>
          <ProposalFacts proposal={proposal} timeZone={timezone} />
          <p>
            <Link href={`/cases/${proposal.case_id}`}>Open case</Link>
          </p>
        </section>
      </div>
    </>
  );
}

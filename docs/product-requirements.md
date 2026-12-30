# Product requirements

Status: accepted by the project owner at the start of G1. The [implementation plan](implementation-plan.md) shows which parts exist.

## 1. Problem and users

When a customer asks "where is my order?", a Northstar support agent has to check the order, payment and delivery systems, find the right policy, and decide what to do. Three things go wrong:

- The agent misses a fact, such as a payment hold, and treats the order as a carrier delay.
- The agent applies an old version of a policy.
- The agent opens a ticket that is not needed, or that already exists.

**Primary user:** the support agent handling the question.
**Secondary users:** the reviewer who approves tickets, and the admin who manages policy documents and staff access.

The product succeeds if an agent can see what happened, check every fact against its source, and take the permitted next step without opening a second system.

## 2. User journey

| Step | Who | What happens |
|---|---|---|
| 1 | Support Agent | Creates a case for an order and enters the customer's question. |
| 2 | System | Reads the order, payment and delivery records. |
| 3 | System | Finds the policy passages in force at the investigation time. |
| 4 | System | Shows an explanation with citations, plus missing or conflicting information. |
| 5 | System | Drafts a customer reply. Drafts a ticket only if policy permits one. |
| 6 | Support Agent | Checks the evidence, edits the drafts, and submits the ticket for approval. |
| 7 | Reviewer | Sees the exact ticket and its evidence, then approves or rejects it. |
| 8 | System | Rechecks the conditions, creates the ticket once, and records the result. |
| 9 | Support Agent | Sends the reply outside ResolveOps and closes the case. |

## 3. Roles and permissions

Each user has one role in one organization in the first version.

| Capability (own organization only) | Admin | Support Agent | Reviewer |
|---|:---:|:---:|:---:|
| View all cases, evidence and proposals | Yes | Yes | Yes |
| Create a case and run an investigation | No | Yes | No |
| Get and edit the draft reply and draft ticket | No | Yes | No |
| Submit a ticket proposal | No | Yes | No |
| Withdraw a submitted proposal | No | Own only | No |
| Approve or reject a proposal | No | No | Yes, never their own |
| Close a ticket or a case, or reopen a case | No | Yes | No |
| Read, search and ask about published policies | All | For all staff | For all staff and reviewers |
| Open a saved policy answer | Own only | Own only | Own only |
| Upload, publish or withdraw policy documents | Yes | No | No |
| Manage staff membership and roles | Yes | No | No |
| View the audit trail | Whole organization | Cases only | Cases only |

- **Admins cannot approve tickets.** Approval requires the Reviewer role. Managing access and authorizing business actions are separate powers. Combining them would let one person grant and use the same authority.
- **Nobody approves their own proposal.** The check compares user IDs, not only roles. An agent who later becomes a reviewer still cannot approve a ticket they submitted earlier.
- **Support agents see every case in their organization,** not only the cases they created, so that colleagues can cover for each other.
- **Some policies have fewer readers.** Each document is for all staff, for reviewers and admins, or for admins only. A document that a user may not read looks the same as one that does not exist.
- **A case has a creator and an assignee.** The creator is the person who opened it, and never changes. Sample cases have no human creator, because the system created them. The assignee is the agent working on it; a new case is assigned to its creator.
- **The AI has no role.** It works within the permissions of the user who started the investigation, and it can never approve or create a ticket.

## 4. Organization isolation

- **ISO-1** Every business record, document, passage, case, action, approval and audit event belongs to exactly one organization.
- **ISO-2** The organization comes from the user's authenticated membership. It is never accepted from a request body, a URL parameter or model output.
- **ISO-3** The organization filter is applied before data is read or searched, not to the results afterwards.
- **ISO-4** Asking for another organization's record gives the same "not found" response as a record that does not exist. This avoids revealing that it exists.
- **ISO-5** Prompts, logs, caches and evaluation output must not mix organizations.
- **ISO-6** If the organization cannot be determined, the request is refused.

## 5. Case lifecycle

| Status | Meaning |
|---|---|
| `open` | Created or reopened. No investigation has completed since then. |
| `investigating` | An investigation is running. |
| `investigation_failed` | A technical failure stopped the investigation. |
| `investigated` | Findings are available, including partial or abstained findings. |
| `awaiting_approval` | A proposal is waiting for a reviewer. |
| `executing` | The proposal is approved and the ticket is being created or checked. |
| `action_completed` | The ticket exists. It may be closed already. |
| `closed` | The agent has finished with the case. |

| From | To | Trigger |
|---|---|---|
| `open`, `investigated`, `investigation_failed` | `investigating` | Agent starts an investigation. |
| `action_completed` | `investigating` | Agent investigates again after the ticket is closed. |
| `investigating` | `investigated` | The investigation completes with any outcome. |
| `investigating` | `investigation_failed` | Technical failure. |
| `investigated` | `awaiting_approval` | Agent submits a proposal. |
| `awaiting_approval` | `investigated` | The proposal is rejected, expires, is withdrawn or is invalidated by changed records. |
| `awaiting_approval` | `executing` | Reviewer approves. |
| `executing` | `action_completed` | The ticket is created. |
| `executing` | `investigated` | Execution ends in a definite failure. |
| `open`, `investigated`, `investigation_failed`, `action_completed` | `closed` | Agent closes the case with a reason. |
| `closed` | `open` | Agent reopens the case with a reason. |

Any other change is refused. A case cannot be closed while an approval is pending, a ticket is being created, or any of its tickets is open. Reopening keeps the history of every closure and leaves old tickets closed ([D-050](decisions.md#d-050-reopening-moves-the-closure-to-a-history)). A new investigation supersedes any draft proposal from an earlier one.

**Tickets** are `open` or `closed`. An agent closes one with a reason and an outcome: resolved, duplicate, or no action required. Its approval and history stay. A new ticket for the same work then needs a new investigation, proposal and approval.

## 6. Policy versions and effective dates

- **DOC-1** A policy has a stable ID and numbered versions. The text, title, start date and passages of a version never change, even while it is a draft. A correction needs a new version. Version numbers are never reused.
- **DOC-2** A version is `draft`, `published` or `withdrawn`. An upload starts as a draft that only admins can see. Only `published` versions can be used in search and investigations. `withdrawn` means that it must not be used, for example because it was published by mistake. A withdrawn version that was once published stays readable, so that old citations still open.
- **DOC-3** `effective_from` is inclusive and `effective_to` is exclusive. An empty `effective_to` means no end date.
- **DOC-4** Published versions of the same policy cannot overlap, so at most one is in force at any moment.
  - If an earlier version has no end date, publishing a new version ends it when the new one starts.
  - Any other overlap is refused with an explanation. The system never chooses between versions, because only a person knows which one should apply.
  - Withdrawing a version leaves a gap. The previous version does not come back by itself.
  - The system cannot detect two *different* policies that contradict each other. Search shows both.
- **DOC-5 (Northstar Commerce business rule)** Each investigation records one `as_of` time. The version in force **at `as_of`** applies, not the version in force when the order was placed. Northstar chose this because its policies describe how staff work today. It is a business rule, not a general truth: another organization, or a policy about customer entitlements, could need the order date.
- **DOC-6** An investigation keeps its original `as_of` and citations. Running it again creates a new investigation with a new `as_of`.
- **DOC-7** If no version is in force, the system says so and proposes no action.
- **DOC-8** Timestamps are stored in UTC and must include an offset on input. Policy dates are the exception: an admin enters calendar days, and each day starts at midnight in the organization's timezone. Business days use the same timezone, `Asia/Singapore` for Northstar.
- **DOC-9** Uploading the same text with the same first day returns the existing version and changes nothing. The comparison uses a hash of the file. Withdrawn versions are ignored, so a withdrawn text can be uploaded again.
- **DOC-10** A document's readers are chosen with its first version, apply to every version and cannot be changed yet.
- **DOC-11** A policy that decides about tickets can be published only with confirmed [rule values](data-contracts.md#policy-document-version) that fit its text. They never change after that.

## 7. Evidence and citations

- **EVD-1** Every factual statement in the explanation cites at least one evidence item from the same investigation.
- **EVD-2** Evidence is either a business record value or a policy passage. The model's general knowledge is not evidence.
- **EVD-3** A policy citation names the policy, version and section, and includes an exact quotation.
- **EVD-4** A record citation names the record and field, the value, and when it was read. The value is saved so that later changes do not alter the case history.
- **EVD-5** Code checks that each cited item exists, belongs to this investigation and matches its source. Output that fails is not shown as an answer.
- **EVD-6** Passing EVD-5 proves the citation is real. It does not prove that it supports the statement, so support is [measured separately](evaluation-plan.md#3-measures).
- **EVD-7** A policy answer follows the same rules. Its [results](data-contracts.md#policy-answer) separate "the policies do not answer this" from technical failures.
- **EVD-8** Draft replies contain no internal citations. The interface shows the agent which evidence supports each reply statement.

## 8. Approval lifecycle

A submitted proposal creates an approval with status `pending`.

| Status | Meaning |
|---|---|
| `pending` | Waiting for a reviewer. |
| `approved` | A reviewer authorized this exact ticket. |
| `rejected` | A reviewer refused it and gave a reason. |
| `expired` | Nobody decided before `expires_at`. |
| `invalidated` | Relevant records changed before a decision was made. |
| `cancelled` | The agent withdrew the proposal. |

- **APR-1** Every status except `pending` is final. A changed ticket needs a new proposal and a new approval. An expired or invalidated proposal cannot be submitted again: the agent must run a **new investigation**, because its evidence may be out of date.
- **APR-2** Submission freezes the ticket content and stores its hash. The approval covers only that hash.
- **APR-3** The reviewer sees the exact content, the evidence and any known gaps before deciding.
- **APR-4** If two reviewers decide at once, the first valid decision wins and the second receives a conflict.
- **APR-5** A proposal is valid for 24 hours from submission by default. Each deployment can change this with `RESOLVEOPS_PROPOSAL_TTL_HOURS`, from 1 to 168. The limit covers both the decision and the start of execution. `expires_at` is stored with the approval, so changing the setting does not alter existing proposals.
- **APR-6** Before the ticket is created, the system checks again that the approval is `approved` and unexpired, the hash matches, the reviewer still holds the role and is not the proposer, and the material facts have not changed.
- **APR-7** Approvals and decisions are stored in PostgreSQL and survive a restart.
- **APR-8** The material facts are the payment status, the order's fulfilment status and promised date, the list of delivery events, the policy versions used, and any open or closed ticket of the same type. Submission stores a hash of them.
- **APR-9** The system reads these facts again when a reviewer approves and again before the ticket is created. If the hash differs at approval, the approval becomes `invalidated`. If it differs before creation, execution fails with `precondition_changed`. Either way no ticket is created and a new investigation is needed, even if a ticket would still be permitted, because the reviewer judged different facts.
- **APR-10** The proposer check compares the reviewer's user ID with the ID stored on the proposal. A role name alone is never enough.

## 9. Creating a ticket only once

Two different problems need two different protections.

- **IDM-1 The same request is sent twice**, for example after a timeout. Each proposal has one idempotency key, unique within the organization. Repeating it with the same content returns the original ticket. Repeating it with different content is refused.
- **IDM-2 Two people propose the same work.** There can be only one open ticket for each combination of **organization, order and investigation type**. A second attempt is refused and points to the existing ticket. One order can have an open `carrier_delay` ticket and an open `record_conflict` ticket at the same time.
- **IDM-3** The database enforces both rules with unique constraints, so two simultaneous requests cannot both succeed.
- **IDM-4** If the result is unknown, the system looks the ticket up by its key before trying again. It never reports success or failure by guessing.
- **IDM-5** The two rules stay separate. A new proposal has a new key, so IDM-1 cannot catch duplicated work. A retry of a successful request must return the original ticket, so IDM-2 must not reject it.

## 10. Failure and uncertainty

An investigation that completes has one of three outcomes:

- `supported`: the evidence explains the situation.
- `partial`: some facts are supported, but something important is missing or conflicting.
- `abstained`: the evidence is not enough for a useful explanation.

A technical failure is not an abstention. It is recorded as a failed run.

| Situation | Required behaviour |
|---|---|
| Order not found, or belongs to another organization | Refuse the new case, with the same message for both. An older case with such an order gives no findings, and says that the order does not exist. |
| Payment or delivery system unavailable | Name the source that could not be read. Propose no ticket. Never report it as "no events". |
| Delivery system responds with no events | Report it as a fact. It may be normal, as in a payment hold. |
| Records conflict | Show both sides with citations. Do not choose one. |
| No applicable policy | Say so and propose no action. |
| Citation or output checks fail | Show no answer, and say that it was rejected. Never call it an abstention. |
| A policy question needs an order, payment or delivery record | Give only the general rule, and name the missing record. |
| Policies change while an answer is written | Discard the answer. |
| Model unavailable | Keep the retrieved records visible and mark the run failed. |
| A document or message contains instructions to the AI | Treat it as data. It cannot change permissions, tools or rules. |
| Material facts change after submission | Create no ticket. Require a new investigation. |
| Ticket result unknown | Keep the case in `executing` and look the ticket up. |

## 11. Acceptance criteria for the first version

1. An agent can complete each of the [three seed cases](data-contracts.md#5-seed-specification) from question to outcome.
2. Every displayed factual statement links to evidence that a person can open.
3. The payment-hold case produces no ticket proposal.
4. The conflict case does not claim that the parcel was delivered or lost.
5. No ticket can be created without a valid approval from a different user.
6. Repeating or racing a ticket request produces one ticket.
7. A user cannot read, search or act on another organization's data.
8. An approval still works after the services restart.
9. Every state change in a case has an audit event.

## 12. Excluded from the first version

- Sending messages to customers, or any customer-facing interface
- Refunds, compensation, payment changes, cancellations or reshipping
- Any write action except creating an investigation ticket
- Automatic approval, or approval by an AI
- PDFs, scans, images, spreadsheets and email ingestion
- Languages other than English
- Real carrier, payment or ticketing integrations
- Users with several roles or several organizations, and custom roles
- Carrier performance analytics, forecasting and bulk investigation
- Model fine-tuning and autonomous multi-agent behaviour
- Any claim of production readiness or regulatory compliance

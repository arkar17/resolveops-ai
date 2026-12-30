# Implementation plan

Status: accepted. G0 to G3 are complete. G4 is closed: its evaluation ran on a local model, which stays experimental. The main parts of [G5 and G6](#milestone-g5-and-g6-in-five-steps) are done. G7, [closing and reply drafts](#g7-and-the-following-milestone), is done, and so are G7.1, G8 and G9. G10 is [**incomplete**](evaluation-summary.md#second-evaluation-incomplete) and paused. G11 prepared the documents for a portfolio. No next milestone is chosen yet. Each milestone ends with a working demonstration, a short report and a review before the next begins. There are no test-count targets. Tests are written for the risks named in each milestone.

## Overview

| Milestone | Result |
|---|---|
| G0 | Reviewed specification |
| G1 | Runnable local foundation with users, organizations and cases |
| G2 | Policy documents and keyword retrieval |
| G3 | Semantic and hybrid retrieval |
| G4 | Policy answers with citations, or a clear "not answered" |
| G5 | Business tools through MCP, eligibility rules and the full investigation |
| G6 | Approval and ticket creation |
| G7 | Closing tickets and cases, reply drafts, and confirmed rule values |
| G7.1 | Reopening cases |
| G8 | A separate commerce service through MCP |
| G9 | Request IDs, logs and metrics, an experimental rule explanation, and a prepared evaluation for Granite |
| G10 | Evaluation of Granite on this Mac. **Incomplete: 4 of 123 requests**, paused because of too little memory. |
| G11 | Portfolio documents: README, diagram, local guide, demo script and evaluation summary |
| Later | Held-out evaluation and hardening. It was called G7 before. |
| Later | Cloud deployment. It was called G8 before. |

## G1: Local foundation

**Goal:** start the project with one documented command, sign in as a seeded user and open a case. No AI is involved.

**Includes**

- `apps/web`, `apps/api` and `infra`, with pinned versions (T-01, T-02)
- Docker Compose with the web app, API and PostgreSQL
- First database migration: organizations, users, memberships, cases and audit events
- Seeded users for both fictional organizations
- Development-only sign-in behind a replaceable interface. The API refuses to start with it outside local mode.
- Organization and role checks in the API, including a decision on row-level security (T-03)
- Pages for sign-in, the case list, case creation, case details and the admin audit trail
- OpenAPI generation and generated TypeScript types
- Health checks, request IDs and structured logs

**Excludes:** Qdrant, LangGraph, MCP, models, order lookup, policy documents, approvals, closing cases, managing staff and cloud services. Adding Qdrant before anything uses it would only make the foundation harder to run. Until G5, a case stores the order ID without checking that the order exists.

**Done when**

1. A new checkout starts by following the README.
2. Each role can do what the permission table allows for the G1 features, and is refused otherwise.
3. A Harborlight user cannot list or open a Northstar case, even with its ID.
4. A forged `org_id` has no effect.
5. Creating a case and its audit event succeeds or fails as one operation.
6. Cases survive a restart.

## G2: Policy documents and keyword retrieval

**Goal:** find the right passage in the right version, and measure how well that works.

**Includes**

- Upload, publish and withdraw Markdown and text policies, with restricted readers
- Unchanging versions, effective dates and passages with exact source positions
- Keyword search in PostgreSQL behind a replaceable interface
- Knowledge pages that open a result at its exact passage
- A development query set and a repeatable evaluation

**Excludes:** Qdrant, embeddings, reranking, models, generated answers, PDFs and other formats. The owner chose to measure keyword search first, so the choices in T-04, T-05 and T-06 move to the next retrieval step.

**Done when** version boundaries, organization filters and reader restrictions pass their tests, and a baseline is recorded with its sample size.

## G3: Semantic and hybrid retrieval

**Goal:** find policies that say the same thing in different words, and measure whether that works.

**Includes**

- Qdrant with BM25, semantic and hybrid search, beside the unchanged full-text search
- One pinned local embedding model, with no external calls
- An indexer that keeps Qdrant in step with PostgreSQL and repairs differences
- A method selector, and a repeatable comparison on two development query sets

**Excludes:** reranking, score thresholds, generated answers and agents.

**Done when** the four methods have been compared on the same queries, access and dates hold in each of them, and the results are recorded with their weaknesses.

## G4: Grounded policy answers

**Goal:** answer a policy question with quotations that a person can check, or say that the policies do not answer it.

**Includes**

- Seven typed results that keep "no evidence" apart from technical failures
- A replaceable model interface, a recommended model (T-07) and a labelled demo mode
- Checks of every citation against the exact passage, and of access and policies after generation
- An Ask page, private saved answers with an end date, and an audit event without text
- Development cases and a budget-limited evaluation runner

**Excludes:** live model calls until the owner approves them, order, payment and delivery records, the investigation workflow, approvals and tickets. The owner limited G4 to policy questions, so the business adapter, LangGraph workflow and eligibility rules move to G5.

**Done when**

1. Invalid citations are never displayed, and each result and access rule is tested with scripted output. *Done.*
2. The owner has run and reviewed the live evaluation, and a baseline is recorded. *Closed by the owner.* All 63 requests ran on a local model, and the [report](../evaluations/answers/REPORT-local-granite-4.2-8b.md) has the weaknesses. An AI reviewed 60 results; a person has not labelled them.

## Milestone G5 and G6 in five steps

Each step ends with a demonstration and a review. **None of them needs a language model.** Code writes the explanation of a case from records and policy quotations, so Granite can stay experimental.

| Step | Result | State |
|---|---|---|
| 1. Safe answers and rules | Answer contract v2 and the eligibility function | **Done**, offline |
| 2. Business records | Order, payment and delivery, read with the right organization | **Done**, without MCP |
| 3. Investigation | A case explained from records, with its evidence | **Done** |
| 4. Proposal and approval | A reviewer approves the exact ticket | **Done** |
| 5. Ticket | Created once | **Done**, inside the same database |

The steps below are the plan as it was. These parts were changed or left out:

| Planned | Now |
|---|---|
| A simulator service through MCP | Typed tools on read-only tables ([D-045](decisions.md#d-045-plain-functions-and-tables-instead-of-langgraph-and-a-simulator)), and the commerce service since G8 |
| An executor with its own credential, and `outcome_unknown` | One transaction ([D-046](decisions.md#d-046-one-transaction-for-the-approval-and-its-ticket)) |
| An admin confirms `rule_parameters` when publishing | Done in G7 |
| A draft reply to the customer, and closing a case or ticket | Done in G7 |

### Step 1: Safe answers and rules

Done in [D-042](decisions.md#d-042-code-writes-the-notes-and-guards-the-conditions) and [D-043](decisions.md#d-043-eligibility-is-one-pure-function), with regression tests from the stored outputs. **Not done:** a warning for admins when an uploaded policy contains text for an AI.

### Step 2: Business records

- Resolve T-08 first, from the current MCP documentation.
- `services/business-simulator` with its own data and three read tools: order, payment status and delivery events.
- One interface in the API, with four separate results: found, not found, unavailable and invalid reply. A test version without a network comes first.
- The organization comes from the session. It is never a tool argument, and the simulator checks it again with its own read-only credential.
- A new case is refused if its order does not exist in the organization.

**Done when** a Harborlight user gets "not found" for `NS-1001` from both the API and the simulator, and a timeout is never shown as "no events".

### Step 3: Investigation

- `rule_parameters` on a policy version, confirmed by an admin, and a holiday calendar. The parameters must match the number in the text.
- Tables for investigations and for evidence as it was at that time, with row-level security
- `eligibility.py` decides. Code writes each statement with its evidence, and all four conditions.
- Plain functions, without LangGraph. D-006 already says that this workflow does not need it. **This changes the plan, so the owner must agree.**

**Done when** the three seed cases give the expected results of the [evaluation plan](evaluation-plan.md#5-development-cases).

### Step 4: Proposal and approval

- New permissions in the existing role table: propose and withdraw (support agent), decide (reviewer). Admins get neither.
- The proposal stores hashes of its content and of the material facts, and ends after 24 hours.
- The decision compares user IDs, reads the facts again, and lets the first of two reviewers win.
- A page for reviewers, and an audit event for each change

**Done when** every approval scenario in the [control tests](evaluation-plan.md#6-control-tests) passes, including a role change after the proposal.

### Step 5: Ticket

- A separate executor with its own write credential. No model and no web request can reach the write tool.
- Two unique constraints: one for the key, and one for an open ticket of the same organization, order and type
- After a timeout, the result is `outcome_unknown` until the ticket is found by its key.

**Done when** repeated, simultaneous and interrupted requests give one ticket, also after a restart.

### Beside these steps: Granite

It stays experimental and is not available in the application. The [requirements for a new evaluation](evaluation-plan.md#12-requirements-for-a-new-granite-evaluation) are written down, and a [new evaluation](../evaluations/policy-answer-v2/RUNBOOK.md) is prepared since G9. The owner approved it, and it is paused after 4 of 123 requests.

### Decisions

The owner decided the business rules ([D-044](decisions.md#d-044-business-rules-for-investigation-tickets)) and the plain functions (D-045) on 2026-12-30. The owner confirmed the hold sentence of `POL-DELAY` v3 in G7. The owner confirmed the limits for Granite in G10.

## G7 and the following milestone

| Part | State |
|---|---|
| A. Close tickets and cases, and confirm rule values | **Done** in G7, and reopening in G7.1 |
| B. Reply drafts for the customer | **Done** in G7. Edited text is not saved. |
| C. A separate commerce service through MCP | **Done** in G8, as `services/commerce` |

The owner's answers are in [D-047](decisions.md#d-047-closing-is-final-and-follows-one-lock-order) and [D-048](decisions.md#d-048-reply-drafts-are-fixed-sentences-and-are-never-stored). The parts below are the plan as it was. None of the parts needs a language model or a paid service.

### Part A: Close tickets and cases

**Why first:** before G7, an open ticket blocked its order and type for good.

- A support agent closes a ticket with an outcome and a reason. A closed ticket never opens again.
- A support agent closes or reopens a case with a reason, as in the [case statuses](product-requirements.md#5-case-lifecycle). A case with a waiting proposal cannot be closed.
- After a ticket is closed, a new one needs a new investigation, a new proposal and a new approval.
- An audit event for each change. The database checks the allowed changes too.
- Also here: an admin confirms the rule values when publishing a policy. Before G7, a newly uploaded `POL-DELAY` stopped all tickets.

**Done when** a closed ticket no longer blocks its order, two people who close at once give one result, and a case with a waiting proposal stays open.

**The owner decides:** who may close a ticket (we suggest the support agent), the list of outcomes, and whether a case with an open ticket may be closed (we suggest no).

### Part B: Reply drafts for the customer

- Code writes the draft from the saved findings, with fixed sentences that follow `POL-COMMS`. An agent edits it and copies it. **Nothing is sent.**
- It never says that a ticket exists before one does, and never says "delivered" or "lost" while records conflict.
- It names what is missing, gives no cause for a payment problem, and shows no internal ID, policy text or reviewer note.
- A new investigation marks an older draft as outdated.

**Done when** the drafts of all seven sample orders pass these checks, and a person has read them.

**The owner decides:** the wording and tone, and whether the edited text is saved. We suggest saving it with the case. An agent could type personal data into it, so it then needs a time limit for deletion.

### Part C: A separate commerce service through MCP

- `services/business-simulator` with its own database and image. The fictional order tables move there.
- Three read-only tools behind the existing `RecordTools` interface. The rules and the workflow do not change.
- The organization comes from the session and is part of the signed service credential, never a tool argument. The service checks it again.
- Time limits, few retries, and tests for no answer, slow answers, invalid answers and wrong organizations
- Tickets stay in this database. So the single transaction of [D-046](decisions.md#d-046-one-transaction-for-the-approval-and-its-ticket) stays, and `outcome_unknown` is not needed yet.

**Checked on 2026-12-30:** the current MCP revision is [2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28/changelog). It has no sessions and uses Streamable HTTP. The [Python SDK 2.x](https://pypi.org/project/mcp/) supports it. How one service signs in to another was settled in [D-052](decisions.md#d-052-resolveops-signs-the-organization-into-a-short-token).

**Cost:** a new image and two more containers, which we expect to add well under 1 GB. An approval must then read records over the network, so a slow service delays approvals.

**Done when** the seed cases give the same results through MCP as today, another organization gets "not found" from both sides, and a timeout is never shown as "no events".

## G5: Business integrations and investigation

**Goal:** explain a real case from separate business systems.

- Define the business adapter interface, and build the simulator with order, payment and delivery read tools
- Connect through MCP with a read-only credential (T-08)
- Add eligibility rules and the LangGraph investigation workflow
- Handle timeouts, unavailable sources and invalid responses
- Validate the order when a case is created

**Done when** all three seed cases work through MCP and have been reviewed against the evaluation plan, an unavailable source is never reported as "no events", and cross-organization reads are refused by both the API and the simulator.

## G6: Approval and ticket creation

**Goal:** perform one controlled write.

- Submit, withdraw, approve, reject, expire and invalidate proposals, with a configurable lifetime
- Add the ticket executor, write tool and separate credential
- Add idempotency, the one-open-ticket rule for each investigation type, and recovery from unknown results
- Add the reviewer page and case audit timeline

**Done when** all approval and duplicate scenarios in the [control tests](evaluation-plan.md#6-control-tests) pass, including a restart between approval and execution.

## Later: Evaluation and hardening

**Goal:** learn how well it works on unseen cases.

- Build the runner's [external input path](evaluation-plan.md#external-input-path)
- Record quality targets, then have the owner run the held-out set
- Review prompt injection, access and failure behaviour
- Review latency and cost, and fix the most important problems
- Publish results with their limits

**Done when** all hard gates pass and the report includes weak results, sample sizes and known risks.

## Later: Cloud deployment

**Goal:** host a demonstration that uses fictional data.

- Select the identity provider and cloud services (T-09, T-10)
- Add managed secrets, backups, monitoring, rollback and cost alerts
- Repeat the access, approval and duplicate checks in the deployed environment
- HTTPS between the API, the indexer and Qdrant, and a refusal to start without it in production

**Done when** the demonstration works with development sign-in disabled. The project spends nothing ([D-036](decisions.md#d-036-spend-nothing-and-cancel-the-paid-evaluation)), so this milestone needs a free option or a new decision by the owner. It would still not make the product production-ready.

## Main risks

| Risk | Response |
|---|---|
| Too much infrastructure before a useful result | Add each technology only in the milestone that uses it. |
| Policy text and rule parameters disagree | An admin confirms both when publishing. Evaluation cases test the boundary. |
| A small dataset gives false confidence | Report counts and avoid general accuracy claims. |
| A real citation does not support its statement | Measure support separately from citation validity. |
| Fast-changing libraries break the plan | Check official documentation and pin versions in the milestone that adds them. |
| Held-out answers leak | Keep them outside the repository and log each use. |

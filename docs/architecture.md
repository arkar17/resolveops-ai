# Architecture

Status: accepted design. G1 to G4 built the web app, authentication, authorization, the case service, policy documents, retrieval, and [policy answers](#7-policy-answers) with their checks. G5 and G6 built the [investigation](#what-g5-implements), approvals and tickets as plain functions and tables. No live generation model is connected. G8 moved the order, payment and delivery records to a separate commerce service, read through MCP. LangGraph and the separate executor are planned. Library features named here must be confirmed against current documentation in the milestone that first uses them.

## 1. Main idea

**The model explains. Code controls.**

The model writes explanations and drafts from evidence it is given. Ordinary code decides who can see data, which policy version applies, whether a ticket is permitted, and whether an approval is valid. A wrong or manipulated model answer can therefore produce poor text, but it cannot grant access or create a ticket.

## 2. System diagram

This is what runs today. The dotted part is built and tested with scripted replies, but no model is connected.

```mermaid
flowchart TB
    agent["Support Agent"] --> web
    reviewer["Reviewer<br/>a different person"] --> web
    web["Web application<br/>Next.js"] --> gate

    subgraph api["ResolveOps API (FastAPI)"]
        gate{"Authorization<br/>session, organization, role"}
        gate --> investigate["Investigation<br/>fixed rules, no AI"]
        gate --> approve["Human approval<br/>checks everything again"]
        gate --> search["Policy search<br/>keywords and meaning"]
        investigate -->|"ticket permitted:<br/>agent proposes"| approve
        approve --> ticket["Ticket<br/>created once"]
        search --> check["Answer checks<br/>format, quotations, conditions"]
    end

    investigate -->|"MCP, read-only,<br/>signed organization"| commerce
    approve -->|"MCP: read again"| commerce
    subgraph shop["Commerce service (fictional)"]
        commerce["Order, payment and<br/>delivery tools"] --> shopdb[("Commerce<br/>database")]
    end

    investigate -->|"policy rules in force"| pg
    ticket --> pg
    search -->|"read and check passages"| pg[("PostgreSQL<br/>policies, cases, approvals,<br/>tickets, audit trail")]
    search --> qdrant[("Qdrant<br/>search index")]
    pg -->|"indexer"| qdrant
    check <-.->|"not connected"| model["Language model<br/>experimental"]

    classDef experimental stroke-dasharray: 5 5
    class model experimental
```

The commerce service has no tool that writes. Tickets are created only in the transaction of an approval, in the database of ResolveOps. LangGraph and a separate ticket executor were planned, and are not part of the diagram.

## 3. Components

| Component | Responsibility | Must not |
|---|---|---|
| `apps/web` | Show cases, evidence, drafts and approvals. | Be trusted for access decisions. Hiding a button is not security. |
| `apps/api` | Identity, authorization, cases, workflow, retrieval, approvals, execution and audit. | Accept an organization ID from the client or model. |
| `services/commerce` | Act as the order, payment and delivery systems of both organizations. | Contain rules, approvals or tickets, or write anything for ResolveOps. |
| PostgreSQL | Hold the authoritative records, policy text and approvals. | |
| Qdrant | Hold a searchable copy of policy passages. It can be rebuilt from PostgreSQL. | Be the only copy of any data. |

The API is one deployable application with internal modules. The ticket executor can run as a second process from the same code. Separate services would add network failures and deployment work without helping the first version.

The commerce service is separate for a reason: it stands in for systems that another team owns. That boundary makes timeouts and partial failures real. It has its own database container and its own networks:

| From | To | Allowed |
|---|---|---|
| API | Commerce service | Yes, with a signed token |
| API | Commerce database | No |
| Commerce service | Database of ResolveOps, search index, internet | No |
| This computer or its browser | Commerce service or database | No port is published |

## 4. Investigation workflow

1. **Load context.** Confirm the user's access, the case and the fixed `as_of` time.
2. **Read records.** Get the order, payment and delivery records through the read tools.
3. **Check records.** Code finds missing data, unavailable sources and conflicts.
4. **Check eligibility.** Code loads the policy versions in force and applies their rule parameters.
5. **Retrieve policy.** Hybrid search finds passages that explain the situation.
6. **Generate.** The model receives only this evidence and returns structured claims, gaps and drafts.
7. **Validate.** Code checks the structure, citations and proposed action. A failed output is rejected as a whole ([D-028](decisions.md#d-028-accept-the-whole-output-or-nothing)).
8. **Save.** Store the result, evidence, draft action and audit events.

The workflow ends here. Approval happens later as normal application logic, using records in PostgreSQL. A reviewer may take hours, and an approval must not depend on a paused AI workflow. See [D-006](decisions.md#d-006-approvals-live-in-postgresql-not-in-the-langgraph-workflow).

If the model proposes a ticket that the rules do not permit, the proposal is blocked. If the rules permit a ticket and the model does not propose one, the agent sees the eligibility result but no draft. Both disagreements are recorded for evaluation.

### What G5 implements

`workflow.py` has steps 2 to 4 as three functions, and `tickets.py` saves the result. Steps 5 to 7 need a model or a search, and do not exist yet.

```text
RecordTools ──> read_records ──> decide ──> explain ──> Investigation
                                   ^           ^
Policies in force, open tickets ───┴───────────┘
```

- **Tools:** `RecordTools` has three lookups and no write. It is made for one organization, from the session. A lookup takes only an order number.
- **Commerce service:** `commerce.py` implements the tools through MCP. Each lookup is one request with a time limit of 3 seconds. A failure is never read as "no record" ([D-051](decisions.md#d-051-a-separate-commerce-service-with-its-own-database)).
- **Same function, three uses:** investigating, proposing and approving all call `investigate`. So a reviewer's approval can never use other rules than the investigation.
- **For LangGraph later:** the steps have typed inputs and outputs, no shared state, no transaction and no saving. A graph can call them as nodes. Approval stays outside the graph ([D-006](decisions.md#d-006-approvals-live-in-postgresql-not-in-the-langgraph-workflow)).
- An investigation takes one request, so the case status `investigating` is not used yet.
- **Reply drafts:** `replies.py` turns the same records into fixed sentences for the customer. A draft appears only if the records still match the latest investigation. It is not stored.

## 5. Authorization

### Before document retrieval

This diagram shows the planned investigation with Qdrant. The search part exists today, and [section 6](#6-policy-documents-and-search) describes it.

```mermaid
sequenceDiagram
    participant U as User
    participant A as API
    participant P as PostgreSQL
    participant Q as Qdrant
    participant M as Model
    U->>A: Investigate case_0001
    A->>A: Verify identity
    A->>P: Load membership and role
    A->>P: Load case within the user's organization
    alt Not permitted or not found
        A-->>U: Refuse
    else Permitted
        A->>P: Find policy versions in force at as_of
        A->>Q: Search with required organization and version filter
        Q-->>A: Passage IDs and scores
        A->>P: Load passages and check organization and version again
        A->>M: Send permitted evidence only
        M-->>A: Structured result
        A-->>U: Validated result
    end
```

1. The API verifies who the user is.
2. It loads their organization and role from PostgreSQL.
3. It checks that the role allows the operation and that the case is in the same organization.
4. Server code builds the search filter. The retrieval function requires an organization context and has no unfiltered mode.
5. Filtering happens **inside** the search. Searching everything and removing results afterwards could leak data and could return too few permitted passages.
6. The API reloads each passage from PostgreSQL and checks it again. An out-of-date index therefore cannot expose a withdrawn or foreign passage.

### Before a business read

1. The case fixes the organization and the order ID.
2. The API signs a token for 60 seconds that contains the organization of the session ([D-052](decisions.md#d-052-resolveops-signs-the-organization-into-a-short-token)). The organization is not a tool argument.
3. The commerce service checks the token, and then its own list of organizations that ResolveOps may read.
4. Its query filters by the organization, and row-level security repeats this.
5. The API checks the organization and order of each record again.

In the first version, the workflow itself makes the three required reads. The model does not choose whether to check payment.

### Before the ticket is created

1. Only the ticket executor holds the write credential.
2. The executor starts from a stored approval, never from model output.
3. It makes every check in [APR-6](product-requirements.md#8-approval-lifecycle).
4. It sends the frozen payload and idempotency key.

This is the design for a separate ticket system. Today tickets are in the database of ResolveOps ([D-046](decisions.md#d-046-one-transaction-for-the-approval-and-its-ticket)).

**Known limit:** that system trusts the write credential. It cannot confirm the approval independently. Anyone who steals that credential could create a ticket without approval. For a real integration, consider short-lived signed authorization for each action.

### What G1 implements

- **Identity:** the browser holds a random session token in an `HttpOnly`, `SameSite=Strict` cookie. PostgreSQL stores only its hash. The API reads the user's organization and role from the database on every request, so a role change applies immediately.
- **Two barriers for isolation:** every query filters by organization, and PostgreSQL row-level security applies the same rule again. Tests check each barrier without the other.
- **Restricted database role:** the API connects as `resolveops_app`, which does not own the tables and cannot bypass row-level security. It can change only the status and closing details of a case, and cannot delete cases or change audit events. Migrations use a different role that the API never receives.
- **Cross-site protection:** the API refuses any state-changing request whose `Origin` is not the web application.
- **Development sign-in:** it needs two explicit settings. The API refuses to start if it is enabled outside development mode, and turning it off ends the sessions it created.

**Known limit:** the `sessions` table has no organization, so row-level security does not cover it. Its token hashes cannot be used to sign in.

## 6. Policy documents and search

### From file to passage

1. An admin uploads one `.md`, `.markdown` or `.txt` file.
2. The API refuses requests over 320 KiB before reading them, and files over 256 KiB. It also refuses invalid UTF-8, control characters and empty files. Nothing is stored for a refused file.
3. It stores the text, a hash and the passages as a **draft**, in one transaction.
4. The admin checks the draft and publishes it. The [date rules](product-requirements.md#6-policy-versions-and-effective-dates) apply at this point.

Passages are created during the upload request. On one Mac, three uploads of the largest allowed file took less than 0.1 seconds each, so a queue would add work without a benefit. Creating vectors is slower, so the [indexer](#keeping-the-index-correct) does it separately.

**What keeps versions unchanged:** the API's database role can update only a version's status and its end, publishing and withdrawal times. It cannot change source text or passages, or delete anything.

**What prevents two versions in force:** changes to one document wait for each other, and a PostgreSQL exclusion constraint refuses overlapping dates even if the code has a mistake.

### Four search methods

| Method | How it finds passages | Where |
|---|---|---|
| Full-text | At least half of the words, ranked with `ts_rank` | PostgreSQL |
| BM25 | Any of the words. Rare words and short passages count more. | Qdrant |
| Semantic | The closest meaning, by comparing vectors | Qdrant and the local model |
| **Hybrid (default)** | Joins the BM25 and semantic lists | Both of the above |

Every search needs a `RetrievalScope`: organization, role and time. The server builds it from the signed-in user. There is no search without one.

If a method cannot be used, the API answers 503 and says so. **It never switches to another method by itself.** The page offers a link to full-text search, which needs only PostgreSQL. Development mode offers all four methods, and any other mode offers hybrid and full-text.

### Full-text search

1. **Filter:** keep passages from the organization, from documents that the role may read, and from published versions in force at that time.
2. **Match:** keep passages that contain at least half of the distinct search words, after removing common words and endings.
3. **Rank:** order them with PostgreSQL's `ts_rank`, with headings weighted above text. Equal scores are ordered by passage ID, so results are repeatable.
4. **Limit:** return at most 20.

This is **PostgreSQL full-text search, not BM25**. `ts_rank` does not consider how rare a word is.

Row-level security repeats the organization, reader and draft rules. It does not check dates, because staff may open old versions. Search words are always sent as parameters.

### BM25, semantic and hybrid search

1. **Check the index.** For this user and time, the versions in the index must be exactly the versions that PostgreSQL permits. If not, the answer is "the index is being updated".
2. **Ask Qdrant.** The filter for organization, readers, publication and dates is part of each query, so nothing else is matched or ranked.
3. **Check in PostgreSQL.** The same rules are applied to every proposed passage, and its hash is compared. The text shown to the user always comes from PostgreSQL.
4. **Check the index again,** in case a policy changed during the search.
5. **Join the lists** for hybrid search.

**BM25** is Qdrant's own BM25 scoring on a full-text index (new in recent versions, used here with 1.21.0), with its default `k` 1.2 and `b` 0.75. It is not a sparse vector. By default, Qdrant counts words across the whole collection, so another organization's documents would change the scores. Each query therefore limits the statistics to the passages that this user may read.

**Semantic search** uses `BAAI/bge-small-en-v1.5`. Queries get the instruction from its model card, and passages do not. Qdrant compares the query with every permitted passage, instead of using an approximate index. That is complete and repeatable, and fast enough for this amount of text.

**Hybrid search** uses reciprocal rank fusion. It takes the first 50 passages of each list, and each list adds `1 / (60 + rank)` to a passage's score. It uses positions because BM25 and vector scores cannot be compared. The API does this step, so that only passages checked in PostgreSQL take part, and equal scores have a fixed order.

### Keeping the index correct

PostgreSQL decides what is published. Qdrant holds a copy that can always be rebuilt.

| Event | Effect on the index |
|---|---|
| Upload | None. Drafts are never indexed. |
| Publish | The indexer adds the version, and changes the end date of the version that it replaced. |
| Withdraw | The indexer removes the version. |

- The **indexer** is a separate process. Every 2 seconds it compares the published versions with `policy_index_versions`, the record of what it wrote, and repairs differences. A failed attempt is simply repeated.
- **Until it has finished,** BM25, semantic and hybrid search refuse to answer the searches that need the changed version. Other searches continue. Users are not affected by changes to documents that they cannot read.
- A version is recorded as `writing` before its passages are sent, and as `ready` after they have been counted. A crash in between leaves it `writing`, and it is written again.
- Each passage has a fixed Qdrant ID, made from the organization and passage ID, so repeated writing cannot create duplicates.
- The indexer also finds missing, extra and lost entries by comparing totals.
- The collection name contains a hash of the model files, preprocessing and BM25 settings. A new configuration gets a new collection, so vectors from two models are never mixed. Old collections are not deleted automatically.

**Least access:** the API has a read-only Qdrant key. Only the indexer can write. Qdrant has no published port. Its copy includes the text of restricted policies, so it needs the same protection as the database.

**No encryption yet:** the key and the passages travel to Qdrant over plain HTTP. Locally they stay on this computer or in the Docker network. The Qdrant client warns about this, and we silence the warning only for this computer's own address. Any other deployment needs HTTPS.

**Nothing leaves the computer:** the model is downloaded once, while the image is built, and its hashes are checked then and at each start. Usage reports of Qdrant and ONNX Runtime are switched off. ONNX Runtime sends them by default, and a test checks that ours does not.

### Showing documents safely

The web app shows source text as plain text. It never turns Markdown or HTML into page elements, so a script in a document is only visible characters.

## 7. Policy answers

### From question to answer

1. **Search** with the user's access and today's policies. At most 8 passages are used, so at most about 10,000 characters.
2. **If nothing was found,** the result is `insufficient_evidence`, and no model is asked.
3. **Generate.** The provider receives the question and these passages, and no user, order or session data. No database connection is held during this time. The limits are one request, 20 seconds and 4,096 output tokens.
4. **Check the output** with the rules below.
5. **Check the user again.** If they signed out, the answer is 401. If their role or organization changed, it is 409.
6. **Check the policies again.** If any version that the user may read was published, withdrawn or replaced, the result is `evidence_changed`.
7. **Save** the answer and an audit event in one transaction, and return it.

If the search itself fails, the API answers 503 and saves nothing. This is never shown as "not answered by the policies".

### What the checks prove

| Check | What it stops |
|---|---|
| Exact JSON shape, sizes and known values | Broken or oversized output |
| Every claim has a citation | Statements without a source |
| Each cited ID is one of the supplied passages | Invented, restricted, foreign or old passages |
| Each quotation is found in that passage. Only line breaks and repeated spaces may differ. | Invented or altered quotations |
| The result fits its content. For example, a conflict needs claims from two passages. | A result that contradicts itself |
| Claims do not name an order that is not in the cited text, and a question about an order is never "answered" | Invented statements about an order |
| Text for an AI is removed from passages before generation, and cannot be cited | Known forms of hidden instructions |
| Claims keep all conditions of an eligibility rule, and each quoted "must not" and "unless" | A rule that sounds simpler than it is |
| A yes-or-no question has a yes or no | An answer that avoids the question |
| Notes can only repeat words of the question | Uncited statements beside the answer |

These checks prove that **a quotation is real**. They do not prove that it supports the claim, or that the answer is correct or complete. The page says this beside each answer. A claim with a number that is neither in its sources nor in the question gets a visible warning.

"What is missing" is written by code. It has no citations, because it describes what the passages do *not* say. The rules look for words, so they cannot find every attack or wrong meaning ([D-042](decisions.md#d-042-code-writes-the-notes-and-guards-the-conditions)). The real limit is that the model has no tools, records or permissions.

### Providers

| Provider | Where it can run | What it does |
|---|---|---|
| None (default) | Everywhere | Shows the passages, and says that no model is connected |
| Demo | Development mode only | Returns scripted answers to fixed questions. They pass through the same checks. |
| Local model | The local evaluation runner only | Sends one request to llama.cpp on the same computer. No key, no cost, no other address. |
| Gemini, free tier | Nowhere. Its evaluation is closed. | Kept as a record, with its tests |
| Anthropic | Nowhere. Its paid evaluation is cancelled. | Kept as a record, with its tests |

All of them implement one small interface with one method, `generate`. There is no fallback from one to another.

### One key reaches the model at most once

The web application sends one key for each submitted question. Before any work, the API stores a reservation in `answer_requests`. It belongs to the organization, the user and the key.

| State | Meaning | If the same request arrives again |
|---|---|---|
| `reserved` | Accepted. The model has **not** been asked. | 409 `in_progress`. If the worker has stopped, the work starts again safely. |
| `sent` | Stored just **before** the model is asked | 409 `in_progress`. If the worker has stopped, 409 `outcome_unknown`, and it is **never sent again**. |
| `finished` | The result is saved, in the same transaction | The same result. A failure of the model, such as a timeout, is also a result. |
| `discarded` | The user's access changed, so the answer was dropped | 409 `access_changed` |

- If any provider is configured, also the demo, a question without a key is refused with 400 `key_required` before any work. Without a provider the key is optional, because nothing can cost money.
- The same key with a different question or search method is refused with 409 `key_reused`.
- **After a crash:** a worker counts as stopped after two minutes, or at once if it reported an error. No background job repeats anything.
- **A slow worker** cannot send after another one has taken over, because each attempt has a number. If it had already sent, it can still save its answer late.
- **This is not "exactly once".** If the API stops while a request is `sent`, the model may have been asked or not, and we cannot find out. So one key means *at most* one request. The user can decide to ask again, which uses a new key and can cost again.
- Reservations hold no question text, only hashes. They are never deleted, so an old key can never reach the model again. The database refuses to move a request back to an earlier state.

### Saved answers

`policy_answers` holds the question, result, claims, versions, times and token counts. `policy_answer_evidence` points to the exact passages. The API's role can add and read rows, but not change or delete them. Row-level security shows a row only to the person who asked. One database function can delete expired rows, and nothing else.

Rejected output is not stored in the application. The evaluation runner keeps it, because its data is fictional.

### Experimental: explaining a rule

`explanations.py` asks a model one fixed question about the rule behind an investigation, and checks the answer like any policy answer. The model gets policy text only, never the records or the result. It is off by default, its only setting is a scripted demo, and Granite is not connected ([D-054](decisions.md#d-054-an-experimental-explanation-of-the-rule-not-of-the-case)).

## 8. Creating the ticket reliably

**Today** the ticket is a table in the same database. Approving, creating the ticket, changing the case and writing the audit events are **one transaction** ([D-046](decisions.md#d-046-one-transaction-for-the-approval-and-its-ticket)):

1. Lock the case. Refuse the proposer, a person who is no longer a reviewer, and other content than the reviewer saw.
2. If the proposal has expired, record that and stop.
3. Lock the organization, order and ticket type. If such a ticket is open, invalidate the proposal.
4. Read the records, policies and open tickets again, and decide again. If a system gives no answer, change nothing. If the facts changed, invalidate the proposal.
5. Save the approval, the ticket, the case status and two audit events.

A crash before the end leaves the proposal pending. Repeating the request after the end returns the same ticket.

**Closing** a ticket or a case is also one transaction with its audit event. Every change locks the case first and the work second, so two requests never wait for each other. Triggers in the database repeat the rules: a closed case gets no ticket, and a case with an open ticket or a waiting proposal does not close ([D-047](decisions.md#d-047-closing-is-final-and-follows-one-lock-order)).

**The rest of this section is the design for a ticket system outside this database.** It is not built.

1. The approval, the audit event and a `pending` execution are saved in **one transaction**. A crash cannot leave an approval that nobody acts on.
2. The executor claims the pending execution and makes the APR-6 checks.
3. It calls the write tool with the idempotency key.
4. On success, it saves the ticket ID, case status and audit event together.
5. On a timeout, it records `outcome_unknown` and looks the ticket up by key.
6. If the ticket exists, it records success. If not, it sends the same request again only while the approval is unexpired. Otherwise it records `approval_expired`.

### Concurrent ticket requests

The ticket system's database makes the final decision, because checking first and inserting later leaves a gap between the two steps.

| Constraint | Purpose |
|---|---|
| Unique on organization and idempotency key | One request creates one ticket |
| Unique on organization, order and investigation type, only where the ticket is open | The same work has one open ticket |

1. The ticket system starts a transaction and looks for the idempotency key. If it exists with the same content hash, it returns the original ticket. If the content differs, it returns `idempotency_conflict`.
2. Otherwise it inserts the ticket. If two requests arrive together, PostgreSQL makes the second wait for the first.
3. If the insert breaks a constraint, the ticket system looks for the key again in a new transaction. If the key now exists, this was the same request, so step 1 applies.
4. If the key does not exist, another proposal opened a ticket of the same type. It returns `open_ticket_exists` with that ticket's ID.

The key is always checked first. Otherwise, a retry of a successful request would be reported as a duplicate of its own ticket. Closing a ticket removes it from the second constraint, so a new one can be opened later.

The API and ticket system do not share a transaction, so a timeout can always leave the result unclear for a moment. The idempotency key makes it safe to ask again.

## 9. Untrusted content

Policy text, delivery notes and customer questions may contain instructions aimed at the model. The prompt sends them as data, in JSON fields apart from the instructions, but **prompt wording is not a security control**. The real protections are:

- The model has no tools and no credentials.
- Server code fixes the organization and order.
- Eligibility, citations and approvals are checked outside the model.
- The interface shows content as text and does not run embedded HTML or scripts.

A manipulated model could still write a misleading explanation. This is why the agent and the reviewer see the evidence itself.

## 10. Observability and privacy

- Each request has an ID that connects API logs, tool calls, the logs of the commerce service and audit events ([D-053](decisions.md#d-053-one-request-id-json-logs-and-plain-metrics)).
- Metrics count investigations, tool calls, failures by cause, and experimental explanations, with their times. They name no organization, person or record.
- Each answer records search and generation times, model and prompt versions, token usage and passage IDs. The log line has only the result, codes and times.
- Logs exclude credentials and full prompts by default.
- The application adds no names, addresses or payment details to the prompt. A user could type them into a question, so the page asks them not to.
- The audit trail is a business record. Technical logs are for debugging and may be deleted sooner.

## 11. Repository structure

```text
apps/web/                      Next.js interface
apps/api/                      FastAPI application, workflow and executor
services/commerce/             Fictional order, payment and delivery system, through MCP
evaluations/                   Evaluation runner and development cases
docs/                          Specifications, decisions and reports
infra/                         Database role setup now, cloud configuration later
compose.yaml                   Local services, at the root so one short command works
```

Contract ownership is described in [Data contracts](data-contracts.md#ownership). `evaluations/` runs the retrieval code directly on a temporary database, so that a changed local policy cannot affect a result. It never owns product contracts.

## 12. Deployment direction

Local development uses Docker Compose. Google Cloud comes later, and no cloud service has been chosen. Hosting for the containers, PostgreSQL, Qdrant and secrets needs a separate review of current features and prices.

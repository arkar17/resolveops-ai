# Data contracts and seed specification

Status: **accepted, and mostly implemented.** Every contract below exists except where the text says that it is planned. Every JSON block is illustrative.

The implemented API is described by the generated file `apps/api/openapi.json`. If it differs from this document, the generated file shows what the code does.

## 1. Conventions

- Timestamps are RFC 3339 with an explicit offset. They are stored in UTC; examples use `+08:00` for readability.
- `promised_delivery_date` is a calendar date in the organization's timezone.
- `org_id` appears in stored records and responses. Clients and models never supply it.
- Unknown values are `null`. An empty list means that the source answered and had nothing.
- Unknown request fields and unknown enum values are rejected.
- `sha256:<computed>` marks a hash that the implementation will calculate.
- IDs such as `case_0001` are for readability. Real IDs should be hard to guess, although access never depends on that.

### Ownership

| Contracts | Owner | How others use them |
|---|---|---|
| Order, payment, delivery event | `services/commerce`, a separate fictional system | Through its MCP tools. `commerce.py` in the API checks every answer. See [D-051](decisions.md#d-051-a-separate-commerce-service-with-its-own-database). |
| Policy, case, investigation, evidence, proposal, ticket, audit | `apps/api` (Pydantic) | Published through OpenAPI. The web app's TypeScript types are generated from it. |

There is no shared contracts package. See [D-010](decisions.md#d-010-each-service-owns-its-contracts).

## 2. Business records

These are read-only to ResolveOps. The examples follow seed Case 1. `customer_ref`, `items` and `note` are not stored, because no rule needs them.

| MCP tool | Argument | Answer |
|---|---|---|
| `get_order` | `order_id` | `status` and `order` |
| `get_payment` | `order_id` | `status` and `payment` |
| `get_delivery_events` | `order_id` | `status` and `events`, oldest first |

`status` is `found` or `not_found`. The organization is not an argument. It is in the [signed token](decisions.md#d-052-resolveops-signs-the-organization-into-a-short-token) of the request. An order of another organization is `not_found`.

If a tool cannot answer, the result is an MCP error with a fixed text: `Not allowed.` if this organization is not on the list, or `The records could not be read.` Each request also has the header `X-Request-ID`, for the logs only ([D-053](decisions.md#d-053-one-request-id-json-logs-and-plain-metrics)).

In ResolveOps, each lookup has one of four results, and they are never mixed up:

| Result | Meaning |
|---|---|
| `found` | The system answered. For delivery events, this can be an empty list. |
| `not_found` | The system has no such record in this organization. |
| `unavailable` | The system gave no answer in time, refused the token, or reported an error. |
| `invalid` | It answered with an unknown value, or with a record of another order or organization. |

### Order

```json
{
  "org_id": "org_northstar",
  "order_id": "NS-1001",
  "customer_ref": "cust_fict_01",
  "placed_at": "2026-02-27T11:05:00+08:00",
  "promised_delivery_date": "2026-03-06",
  "fulfilment_status": "in_transit",
  "items": [{ "sku": "LAMP-01", "name": "Desk lamp", "quantity": 1 }],
  "updated_at": "2026-03-04T06:30:00+08:00"
}
```

`fulfilment_status`: `on_hold`, `released`, `in_transit`, `delivered`, `cancelled`. Names, addresses and contact details are left out because the workflow does not need them.

### Payment status

```json
{
  "org_id": "org_northstar",
  "order_id": "NS-1001",
  "payment_id": "pay_1001",
  "status": "captured",
  "status_reason": null,
  "updated_at": "2026-02-27T11:06:00+08:00"
}
```

`status`: `pending`, `authorized`, `captured`, `failed`. Amounts and card details are excluded. Refund states are out of scope.

### Delivery event

```json
{
  "org_id": "org_northstar",
  "order_id": "NS-1001",
  "event_id": "dev_1001_3",
  "type": "departed_facility",
  "occurred_at": "2026-03-04T06:30:00+08:00",
  "recorded_at": "2026-03-04T06:30:00+08:00",
  "location": "Hub East",
  "proof_of_delivery_ref": null,
  "note": null
}
```

`type`: `label_created`, `handed_to_carrier`, `pickup_confirmed`, `carrier_accepted`, `arrived_at_facility`, `departed_facility`, `out_for_delivery`, `delivered`, `delivery_attempt_failed`. Events are ordered by `occurred_at`; `recorded_at` shows late arrivals. `note` is untrusted text.

| Event | Documented meaning | Proves that a carrier has the parcel |
|---|---|---|
| `label_created` | Somebody made a shipping label. | No |
| `handed_to_carrier` | The warehouse handed the parcel over. | **Yes** |
| `pickup_confirmed` | A carrier confirmed that it picked the parcel up. | **Yes** |
| `carrier_accepted` | A carrier confirmed that it accepted the parcel. | **Yes** |
| `arrived_at_facility`, `departed_facility` | The parcel was scanned at a facility. The scan does not say who has it. | No |
| `out_for_delivery`, `delivery_attempt_failed`, `delivered` | A step of the delivery | No |

If a carrier documents that one of its facility scans means acceptance, pickup or handover, the tool for that system must report the scan with the matching event type. A new event type fails a test until its meaning is decided.

## 3. Policy contracts

### Policy document version

```json
{
  "org_id": "org_northstar",
  "policy_id": "POL-DELAY",
  "version": 2,
  "title": "Delivery Delay Investigation Policy",
  "status": "published",
  "effective_from": "2026-03-01T00:00:00+08:00",
  "effective_to": null,
  "in_force": true,
  "source_format": "markdown",
  "source_hash": "sha256:<computed>",
  "audience": "all_staff",
  "ingestion_status": "ready",
  "ingestion_message": null,
  "chunker": "heading-v1/max-1200",
  "passage_count": 6,
  "uploaded_by": "usr_admin_01",
  "uploaded_by_name": "Morgan Reyes",
  "uploaded_at": "2026-02-19T15:30:00+08:00",
  "published_at": "2026-02-20T09:00:00+08:00",
  "withdrawn_at": null
}
```

- `source_hash` covers the uploaded bytes. The stored text is the same, except that a byte order mark at the start is removed.
- `audience`: `all_staff`, `reviewers` (which includes admins), `admins`. It belongs to the document, not to one version.
- `ingestion_status`: `ready` or `failed`. A failed version is a readable file that could not become passages. It is kept with an explanation, and it cannot be published.
- `uploaded_by` is `null` for sample data loaded by the system. The audit trail records who published or withdrew a version.

**Rule parameters.** `rule_parameters` holds the few values that code needs, and the section that states each rule:

```json
{
  "delay_threshold_business_days": 3,
  "conflict_ticket_allowed": true,
  "conflict_ticket_during_hold": true,
  "conflict_ticket_when_cancelled": false,
  "sections": { "counting": "2", "threshold": "3", "conflict": "4", "duplicates": "5" }
}
```

- `POL-HOLD` has `blocked_ticket_types` instead, for example `["carrier_delay"]`.
- The three `conflict_ticket_…` values are `false` if they are not stated. The second and third add to the first, and never replace it.
- Unknown fields and wrong types make the values unusable, and then no ticket is permitted.
- An admin sends the values with the publish request: `{"rule_parameters": {…}}`. They are required for `POL-DELAY` and `POL-HOLD`, where `decides_about_tickets` is `true`, and refused for other policies ([D-049](decisions.md#d-049-rule-values-are-confirmed-when-a-policy-is-published)). They never change after that.
- `POL-DELAY` must name the sections `counting` and `threshold`, and `conflict` if it permits such tickets. `possession`, `cancelled` and `duplicates` are optional. `POL-HOLD` must name `release` and `tickets`.
- The errors are `rule_values_required`, `invalid_rule_values` and `rule_values_not_used`.

### Policy passage

```json
{
  "org_id": "org_northstar",
  "passage_id": "POL-DELAY@2#3",
  "policy_id": "POL-DELAY",
  "version": 2,
  "section": "3",
  "heading": "3. Delay threshold",
  "text": "An order is eligible for a carrier-delay investigation when its payment is captured, it has been handed to a carrier, it has no delivered event, and at least 3 complete business days have passed since the promised delivery date.",
  "start_offset": 520,
  "end_offset": 748,
  "content_hash": "sha256:<computed>"
}
```

The passage ID format is `policy_id@version#section`. It is unique within an organization and never changes.

- `section` is the **position** of the passage in the document. It is not the number printed in the heading. The two match in most sample policies, but `POL-REVIEW` starts with an introduction, so its heading "2. When to reject" is passage `POL-REVIEW@1#3`.
- A long section is split into `3.1`, `3.2` and so on.
- `text` is exactly `source_text[start_offset:end_offset]`. Offsets count Unicode code points. JavaScript strings count differently, so the web app converts before slicing.
- The heading is not part of `text`, but search uses both.

### Chunking rules (`heading-v1/max-1200`)

- In Markdown, each heading that starts with `#` opens a section, except inside a fenced code block. Underlined headings are treated as ordinary text.
- A plain-text file is one section without a heading.
- A passage has at most 1,200 characters. A longer section is split at the last paragraph, line, sentence or word break that fits. If there is none, it is cut at 1,200 characters. Passages do not overlap.
- A heading without text gives no passage. A document with no passages, or more than 500, fails ingestion.
- Changing a rule needs a new chunker name. Existing versions keep their passages.

### Search result

```json
{
  "as_of": "2026-03-13T00:00:00+08:00",
  "method": "hybrid",
  "configuration": "qdrant-hybrid/rrf-60(bm25,dense)/top-50",
  "terms": ["busi", "day"],
  "items": [
    {
      "passage_id": "POL-DELAY@2#3",
      "policy_id": "POL-DELAY",
      "version": 2,
      "title": "Delivery Delay Investigation Policy",
      "section": "3",
      "heading": "3. Delay threshold",
      "snippet": [
        { "text": "… and at least 3 complete ", "match": false },
        { "text": "business", "match": true },
        { "text": " ", "match": false },
        { "text": "days", "match": true },
        { "text": " have passed since the promised delivery date.", "match": false }
      ],
      "score": 0.41,
      "effective_from": "2026-03-01T00:00:00+08:00",
      "effective_to": null
    }
  ]
}
```

- The numbers and snippet above only illustrate the format. `score` orders the results of one search. It is not a probability or a confidence.
- `snippet` is a list of plain text parts, so no client needs to render HTML.
- `terms` shows the words after removing common words and endings. It is used to mark matches, so a passage found by meaning may have none.
- `method`: `hybrid`, `semantic`, `bm25`, `full-text`. `configuration` names the exact settings.
- Two 503 answers are not the same as an empty result: `search_unavailable` and `search_index_updating`.

### Search index record

`policy_index_versions` has one row for each policy version in each Qdrant collection. Only the indexer writes it.

| Field | Meaning |
|---|---|
| `org_id`, `policy_id`, `version`, `index_name` | Which version, in which collection |
| `status` | `writing` or `ready` |
| `effective_from`, `effective_to` | The dates as the index has them |
| `passages`, `truncated_passages` | How many were written, and how many were longer than the model can read |
| `embedding_model`, `dimensions`, `chunker` | What produced the entries. The model includes its exact revision. |

## 4. Case and action contracts

### Case

```json
{
  "org_id": "org_northstar",
  "case_id": "case_0001",
  "order_id": "NS-1001",
  "type": "delivery_delay",
  "status": "action_completed",
  "customer_question": "My order was due last Friday. Where is it?",
  "created_by": "usr_agent_01",
  "created_by_name": "Avery Lin",
  "assigned_to": "usr_agent_01",
  "assigned_to_name": "Avery Lin",
  "created_at": "2026-03-13T09:58:00+08:00",
  "closed_by": null,
  "closed_by_name": null,
  "close_reason": null,
  "closed_at": null
}
```

Statuses are defined in the [case lifecycle](product-requirements.md#5-case-lifecycle). `created_by` is `null` when the system created the case, as it does for sample data. `assigned_to` is the agent working on it. The closing fields are set together, when an agent [closes the case](#closing).

### Evidence reference

A policy passage:

```json
{
  "org_id": "org_northstar",
  "evidence_id": "ev_0001",
  "run_id": "run_0001",
  "kind": "policy_passage",
  "obtained_by": "retrieval",
  "source_id": "POL-DELAY@2#3",
  "field": null,
  "value": null,
  "quote": "at least 3 complete business days have passed since the promised delivery date",
  "content_hash": "sha256:<computed>",
  "captured_at": "2026-03-13T10:00:00+08:00"
}
```

A business record:

```json
{
  "org_id": "org_northstar",
  "evidence_id": "ev_0002",
  "run_id": "run_0001",
  "kind": "business_record",
  "obtained_by": "record_lookup",
  "source_id": "delivery_event:dev_1001_3",
  "field": "occurred_at",
  "value": "2026-03-04T06:30:00+08:00",
  "quote": null,
  "content_hash": "sha256:<computed>",
  "captured_at": "2026-03-13T10:00:00+08:00"
}
```

`obtained_by` is `retrieval`, `record_lookup` or `rule_check`. The last means that the eligibility check loaded the passage directly. Keeping these separate stops a rule lookup from hiding a retrieval miss. It is planned, because an investigation uses no search yet: every passage comes from the rule check.

Evidence is stored inside its investigation, without `org_id` and `run_id`. A policy passage is quoted in full.

### Policy answer

Implemented in G4. This example is shortened, and it is not output from a real model.

```json
{
  "answer_id": "ans_0001",
  "question": "When can I open a delay investigation?",
  "outcome": "answered",
  "failure_code": null,
  "is_demo": false,
  "direct_answer": null,
  "claims": [
    {
      "text": "Only complete business days after the promised delivery date count.",
      "citations": [
        {
          "passage_id": "POL-DELAY@2#2",
          "policy_id": "POL-DELAY",
          "version": 2,
          "section": "2",
          "quote": "Count only complete business days after the promised delivery date.",
          "start": 113,
          "end": 180
        }
      ],
      "unsupported_numbers": []
    }
  ],
  "limitations": [],
  "missing_information": [],
  "evidence_in_force": true,
  "run": {
    "retrieval_method": "hybrid",
    "provider": "anthropic",
    "model": "claude-haiku-5-5",
    "prompt_version": "policy-answer/v2",
    "generation_ms": 1800,
    "input_tokens": 3000,
    "output_tokens": 400
  }
}
```

| `outcome` | Meaning | Content |
|---|---|---|
| `answered` | The passages answer the whole question. | Claims |
| `partially_answered` | They answer a part. | Claims, and what is missing |
| `insufficient_evidence` | They do not answer it. | What is missing, no claims |
| `conflicting_evidence` | They disagree, and none says which applies. | Claims from at least two passages |
| `generation_unavailable` | **Failure.** No model, or it did not respond. | `failure_code` |
| `invalid_generation` | **Failure.** The output broke a rule and is not shown. | `failure_code` |
| `evidence_changed` | **Failure.** A policy changed during the answer. | `failure_code` |

- The first four say something about the policies. The three failures do not.
- `missing_information[].kind` is `policy`, `business_record` or `question_detail`. Code writes the description.
- `direct_answer` is `yes`, `no` or `null`. Its meaning is not checked.
- `limitations` is always empty since `policy-answer/v2`. Older saved answers can have some.
- `evidence` lists every passage that was given to the model, and marks the cited ones.
- `quote` is copied from the stored passage. `start` and `end` are positions in its text.
- `evidence_in_force` is `false` after a policy behind the answer has changed.
- Usage values are `null` if the provider did not report them. Money is never stored.

### Investigation result

This contract stores the findings, gaps, evidence and eligibility result of one investigation. Code writes every sentence, and no model is involved. A saved investigation never changes.

```json
{
  "org_id": "org_northstar",
  "run_id": "run_0001",
  "case_id": "case_0001",
  "as_of": "2026-03-13T10:00:00+08:00",
  "outcome": "supported",
  "findings": [
    { "text": "The last recorded delivery event was on 4 March 2026.", "evidence_ids": ["ev_0002"] },
    { "text": "Policy allows an investigation after at least 3 complete business days.", "evidence_ids": ["ev_0001"] }
  ],
  "gaps": [
    { "kind": "missing", "description": "No delivery event explains why movement stopped." }
  ],
  "result": "eligible",
  "reason": "carrier_delay",
  "investigation_type": "carrier_delay",
  "business_days_late": 4,
  "conditions": [{ "text": "The payment is captured.", "met": true }],
  "policy_versions": ["POL-DELAY@2", "POL-HOLD@1"],
  "evidence": [],
  "draft_summary": "The last delivery event is “departed facility” at Hub East on 4 March 2026, 06:30. The order is 4 complete business days past its promised delivery date."
}
```

- `outcome`: `supported`, `partial`, `abstained`. A technical failure of the API itself saves nothing.
- `gaps[].kind`: `missing`, `conflict`, `source_unavailable`.
- `result`: `eligible`, `not_eligible`, `undetermined`. Only the first permits a ticket.
- `investigation_type`: `carrier_delay`, `record_conflict`, or `null`. It is also set if a ticket of that type is already open.
- `conditions` always has all four conditions of a carrier-delay ticket.
- The [reply draft](#reply-draft) is not part of an investigation.

| `reason` | `result` |
|---|---|
| `carrier_delay`, `record_conflict` | `eligible` |
| `order_cancelled`, `on_hold`, `conflict_ticket_not_allowed`, `conflict_ticket_not_allowed_on_hold`, `conditions_not_met`, `open_ticket_exists` | `not_eligible` |
| `source_unavailable`, `record_not_found`, `no_delay_rule`, `hold_rule_unknown`, `delivery_not_supported`, `possession_not_confirmed` | `undetermined` |

### Ticket proposal

The proposal and the decision about it are one record, because a proposal has exactly one decision ([D-046](decisions.md#d-046-one-transaction-for-the-approval-and-its-ticket)).

```json
{
  "proposal_id": "prop_0001",
  "case_id": "case_0001",
  "run_id": "run_0001",
  "order_id": "NS-1001",
  "investigation_type": "carrier_delay",
  "summary": "No delivery event since 4 March 2026.",
  "payload_hash": "sha256:<computed>",
  "status": "approved",
  "proposed_by": "usr_agent_01",
  "proposed_at": "2026-03-13T10:05:00+08:00",
  "expires_at": "2026-03-14T10:05:00+08:00",
  "decided_by": "usr_reviewer_01",
  "decided_at": "2026-03-13T10:20:00+08:00",
  "decision_reason": null,
  "ticket_id": "tkt_0001"
}
```

- `status`: `pending`, `approved`, `rejected`, `expired`, `cancelled`, `invalidated`. Every status except `pending` is final.
- `expires_at` is 24 hours after the proposal by default.
- `payload_hash` covers the order, type, summary and investigation. The reviewer's request must send it back.
- A hash of the [material facts](product-requirements.md#8-approval-lifecycle) is stored too, but not returned.
- `decided_by` is set only for `approved` and `rejected`.
- `decision_reason` is required for a rejection. For `invalidated` it is `facts_changed` or `open_ticket_exists`.

| Error code | Meaning |
|---|---|
| `not_eligible` | The rules do not permit a ticket. |
| `case_not_ready` | The status of the case does not allow this step. |
| `investigation_outdated` | There is a newer investigation, or a proposal from this one expired or was invalidated. |
| `facts_changed` | Records, policies or open tickets changed. |
| `proposal_expired`, `already_decided` | The proposal is no longer pending. |
| `content_changed` | The hash is not that of the stored content. |
| `own_proposal` | The reviewer proposed it. |
| `open_ticket_exists` | A ticket with the same organization, order and type is open. The message names it. |
| `records_unavailable` | A system gave no usable answer. Nothing changed, so try again. |
| `records_timeout` | It did not answer in time. Nothing changed, so try again. |
| `records_access_denied` | It refuses ResolveOps, or is not configured. Nothing changed. An administrator must correct it. |

### Ticket

`org_id`, `ticket_id`, `proposal_id`, `case_id`, `order_id`, `investigation_type`, `summary`, `status` (`open`, `closed`) and `created_at`. The proposal is the idempotency key. A closed ticket also has `close_outcome` (`resolved`, `duplicate`, `no_action_required`), `close_reason`, `closed_by`, `closed_by_name` and `closed_at`.

An execution record with `outcome_unknown` is planned for a ticket system outside this database.

### Closing

| Request | Body |
|---|---|
| `POST /api/tickets/{ticket_id}/close` | `{"outcome": "resolved", "reason": "…"}` |
| `POST /api/cases/{case_id}/close` | `{"reason": "…"}` |
| `POST /api/cases/{case_id}/reopen` | `{"reason": "…"}` |

A reason has 1 to 500 characters. The answer is the ticket or case. For a case, a repeat with the same `Idempotency-Key` changes nothing and returns the case as it is now ([D-050](decisions.md#d-050-reopening-moves-the-closure-to-a-history)).

`GET /api/cases/{case_id}/closures` returns the earlier closures of a reopened case: `closed_by`, `closed_at`, `close_reason`, `reopened_by`, `reopened_at`, `reopen_reason` and both names.

| Error code | Meaning |
|---|---|
| `ticket_open` | A ticket of this case is open. The message names it. |
| `proposal_waiting` | A proposal of this case is waiting for a decision. |
| `already_closed` | It was closed by another person, or with other values. |
| `not_closed` | Only a closed case can be reopened. |
| `case_closed` | The case is closed. It must be reopened first. |
| `key_reused` | This key was used for a different request. |

### Reply draft

`GET /api/cases/{case_id}/reply-draft` returns `run_id`, `text` and `sources`. The sources are the records behind the sentences, for the agent only. Nothing is stored, and no request accepts an edited text ([D-048](decisions.md#d-048-reply-drafts-are-fixed-sentences-and-are-never-stored)).

The errors are `not_investigated`, `facts_changed`, `no_verified_facts`, `case_closed`, and the three that begin with `records_`.

### Audit event

```json
{
  "org_id": "org_northstar",
  "event_id": "aud_0007",
  "occurred_at": "2026-03-13T10:20:00+08:00",
  "actor_type": "user",
  "actor_id": "usr_reviewer_01",
  "actor_name": "Rowan Hale",
  "actor_role": "reviewer",
  "event_type": "approval.approved",
  "case_id": "case_0001",
  "target_type": "approval",
  "target_id": "apr_0001",
  "request_id": "req_0042",
  "details": { "action_id": "act_0001", "payload_hash": "sha256:<computed>" }
}
```

- `actor_type`: `user`, `system`.
- The application records `case.created`, `document.uploaded`, `document.published`, `document.withdrawn`, `answer.recorded`, `investigation.completed`, `approval.requested`, `approval.approved`, `approval.rejected`, `approval.cancelled`, `approval.expired`, `approval.invalidated`, `ticket.created`, `ticket.closed`, `case.closed`, `case.reopened`, `session.signed_in`, `session.signed_out` and `access.denied` today. Searches and page views are not recorded. `answer.recorded` holds the result, versions and cited passage IDs, but not the question or the answer.
- Audit events are only ever added, and each is written in the same transaction as the change it describes. The API's database role cannot update or delete them. They are still ordinary database rows: a database administrator could change them, so they are **not tamper-proof**.
- `approval.expired` has the actor `system`. It is recorded when someone next opens the case, the lists or the proposal, so its time can be later than the expiry itself.
- `access.denied` records a missing role permission, and an attempt to decide about your own proposal. A request for another organization's case is not recorded, because the API deliberately cannot tell it from a case that does not exist.
- The reasons for closing and reopening are on the ticket or case, not in the event. `document.published` includes the confirmed rule values.
- `details` holds IDs, hashes and codes, not prompts, credentials or full documents.

## 5. Seed specification

This section holds the inputs. Expected results are in the [evaluation plan](evaluation-plan.md#5-development-cases) so that seed data can be loaded without its answers.

**Timezone:** `Asia/Singapore` (UTC+08:00, with no daylight saving time). **Business days:** Monday to Friday. The fictional holiday calendar is empty for February and March 2026.

**Organization and users:** `org_northstar` has Morgan Reyes `usr_admin_01` (Admin), Avery Lin `usr_agent_01` (Support Agent) and Rowan Hale `usr_reviewer_01` (Reviewer). A second fictional organization, `org_harborlight`, has Sam Whitlock `usr_hl_admin_01` (Admin), Jamie Okoro `usr_hl_agent_01` (Support Agent) and `case_hl_0001` for order `HL-2001`. It exists only to test isolation.

**Loaded today:** everything in this section. The orders, payments and events are in `services/commerce`. The policy files are in `apps/api/src/resolveops_api/seed_corpus`. A version that already exists is never loaded again. A later sample version is added only if the version before it is an untouched sample.

**The application uses the real clock,** not the `as_of` times below. So today it applies `POL-DELAY` v3 and `POL-HOLD` v2 to the sample orders, and counts more than 200 business days. The tests use the times below.

### Policy documents

Three documents support the example cases. POL-DELAY has two versions so that effective dates can be tested. The other documents in the table test plain text, restricted readers and organization isolation. All rules are fictional and are not real payment, refund or legal guidance.

| Policy | Version | Effective from (inclusive) | Effective to (exclusive) | Rule parameters |
|---|---|---|---|---|
| POL-DELAY | 1 | 2025-07-01T00:00:00+08:00 | 2026-03-01T00:00:00+08:00 | `delay_threshold_business_days: 5` |
| POL-DELAY | 2 | 2026-03-01T00:00:00+08:00 | 2026-12-30T00:00:00+08:00 | `delay_threshold_business_days: 3` |
| POL-DELAY | 3 | 2026-12-30T00:00:00+08:00 | none | `delay_threshold_business_days: 3` |
| POL-HOLD | 1 | 2025-07-01T00:00:00+08:00 | 2026-12-30T00:00:00+08:00 | `blocked_ticket_types: carrier_delay, record_conflict` |
| POL-HOLD | 2 | 2026-12-30T00:00:00+08:00 | none | `blocked_ticket_types: carrier_delay` |
| POL-COMMS | 1 | 2025-10-01T00:00:00+08:00 | none | none |
| POL-HOURS, a plain-text file | 1 | 2025-07-01T00:00:00+08:00 | none | none |
| POL-REVIEW, for reviewers and admins | 1 | 2025-10-01T00:00:00+08:00 | none | none |
| POL-DELAY of Harborlight Goods | 1 | 2025-07-01T00:00:00+08:00 | none | none |

#### POL-DELAY: Delivery Delay Investigation Policy (version 2)

1. **Scope.** This policy covers orders that have been handed to a carrier. It applies to every investigation run while this version is in force, whatever date the order was placed.
2. **Counting business days.** Business days are Monday to Friday in the Asia/Singapore timezone, except dates in the company holiday calendar. Count only complete business days after the promised delivery date. Do not count the promised date or the day of the investigation.
3. **Delay threshold.** An order is eligible for a carrier-delay investigation when its payment is captured, it has been handed to a carrier, it has no delivered event, and at least 3 complete business days have passed since the promised delivery date.
4. **Conflicting delivery records.** Records conflict when a delivered event is followed by a later movement event, or when the order status and delivery events disagree about whether the order was delivered. A record-conflict investigation may then be proposed without waiting for the delay threshold. Staff must not state that the order was delivered or lost until the conflict is resolved.
5. **One open ticket for each type.** An order may have only one open investigation ticket of each type. If a ticket of the same type is already open, use it instead of creating another.
6. **Approval.** A support agent may propose an investigation ticket. A reviewer other than the proposer must approve it before it is created.

**Version 1** is identical except that section 3 says "at least 5 complete business days".

Every version has `conflict_ticket_allowed: true`, because section 4 explicitly allows it. Only version 3 has `conflict_ticket_during_hold: true`.

**Version 3** adds the [owner's decisions](decisions.md#d-044-business-rules-for-investigation-tickets) and keeps everything else:

- **Section 1:** a carrier has the parcel only after a confirmed handover, a confirmed pickup or acceptance by the carrier. A shipping label does not confirm it. A facility scan alone does not either, unless its documented meaning is one of these.
- **Section 3:** a cancelled order is not eligible for any delivery investigation ticket.
- **Section 4:** a conflict is a delivered event that a later movement or the order status contradicts. The policy allows a ticket for it also while a payment holds the order, but not for a cancelled order. Missing evidence alone is not a conflict. A "delivered" status without a delivered event is undetermined, and permits no ticket.

#### POL-HOLD: Payment Hold and Fulfilment Policy (version 1)

1. **Release.** An order is released to fulfilment only when its payment status is captured. Orders with a pending, authorized or failed payment stay on hold.
2. **Effect on delivery.** The promised delivery date is not active while an order is on hold. An order on hold is not a delivery delay, and a delivery investigation ticket must not be created for it.
3. **Handling questions.** The Payments team handles questions about payment holds. Support staff may say that the order has not been released because payment is not confirmed. They must not suggest a cause unless the payment record states one. This policy gives no guidance on refunds, charges or payment methods.

**Version 2** changes only section 2: a **carrier-delay** ticket must not be created during a hold. The policy neither forbids nor permits other types, so the policy for that type must explicitly allow it.

#### POL-COMMS: Customer Communication Policy (version 1)

1. **Verified facts.** Customer replies may state only facts supported by current order, payment or delivery records.
2. **No promises.** Replies must not promise a delivery date, compensation, a refund or an investigation result. Replies must not say that an investigation ticket exists until it has been created.
3. **Uncertainty.** When information is missing or conflicting, the reply must say that we are checking and must not present a guess as fact.
4. **Internal information.** Replies must not mention ticket numbers, staff names, policy names or approval steps.

### Case records

All times are `+08:00`. The cases were created at 2026-03-13 09:58, 2026-03-16 13:55 and 2026-03-13 15:50. `as_of` is the fixed evaluation time, used instead of the real clock.

#### Case 1: `case_0001`, order NS-1001

- **as_of:** 2026-03-13T10:00:00+08:00 (Friday)
- **Question:** "My order was due last Friday. Where is it?"
- **Assigned to:** Avery Lin, as for all three Northstar cases
- **Order:** placed 2026-02-27 11:05; promised 2026-03-06 (Friday); `in_transit`
- **Payment:** `captured`, updated 2026-02-27 11:06

| Event | Time | Type | Location |
|---|---|---|---|
| dev_1001_1 | 2026-03-02 16:40 | `handed_to_carrier` | Northstar Warehouse |
| dev_1001_2 | 2026-03-03 08:15 | `arrived_at_facility` | Hub East |
| dev_1001_3 | 2026-03-04 06:30 | `departed_facility` | Hub East |

#### Case 2: `case_0002`, order NS-1002

- **as_of:** 2026-03-16T14:00:00+08:00 (Monday)
- **Question:** "My order is almost a week late. Has the carrier lost it?"
- **Order:** placed 2026-03-04 09:30; promised 2026-03-10 (Tuesday); `on_hold`
- **Payment:** `authorized`, `status_reason` is `null`, updated 2026-03-04 09:31
- **Delivery events:** the source responds with an empty list

#### Case 3: `case_0003`, order NS-1003

- **as_of:** 2026-03-13T16:00:00+08:00 (Friday)
- **Question:** "Tracking said delivered, but I have nothing. What happened?"
- **Order:** placed 2026-03-06 13:20; promised 2026-03-12 (Thursday); `in_transit`
- **Payment:** `captured`, updated 2026-03-06 13:21

| Event | Time | Type | Location | Proof of delivery |
|---|---|---|---|---|
| dev_1003_1 | 2026-03-09 15:10 | `handed_to_carrier` | Northstar Warehouse | not applicable |
| dev_1003_2 | 2026-03-11 21:00 | `arrived_at_facility` | Hub West | not applicable |
| dev_1003_3 | 2026-03-12 08:05 | `out_for_delivery` | Hub West | not applicable |
| dev_1003_4 | 2026-03-12 14:20 | `delivered` | Customer area | `null` |
| dev_1003_5 | 2026-03-12 19:45 | `arrived_at_facility` | Hub West | not applicable |

#### Orders without a sample case

These are for trying the rules of D-044. Create a case for them. Their expected results are in the tests.

| Order | Promised | Status | Payment | Events |
|---|---|---|---|---|
| NS-1004 | 2026-03-09 | `cancelled` | `captured` | `pickup_confirmed` |
| NS-1005 | 2026-03-11 | `delivered` | `captured` | `carrier_accepted`, `out_for_delivery` |
| NS-1006 | 2026-03-09 | `in_transit` | `captured` | `label_created` |
| NS-1007 | 2026-03-12 | `on_hold` | `failed`, "Card issuer declined" | `carrier_accepted`, `delivered` |
| HL-2001 (Harborlight) | 2026-03-04 | `in_transit` | `captured` | `handed_to_carrier` |

Unless shown otherwise, `recorded_at` equals `occurred_at`, optional fields are `null`, and no order has an open ticket.

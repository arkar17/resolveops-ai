# Decisions

Status: **accepted** by the project owner after the G0 review, with the changes marked "Owner decision". Each entry records the choice, the reason and the cost.

## Decisions made

### D-001: Start with one workflow and one write action

**Choice:** Build only delivery-delay investigation, with ticket creation as the only write.
**Why:** One complete, controlled workflow teaches more than several unfinished ones.
**Cost:** The product looks narrow at first.

### D-002: Use one API application, not many services

**Choice:** Keep cases, retrieval, workflow and approvals as modules in one FastAPI application. Only the business simulator is separate.
**Why:** One application is easier to run, debug and keep consistent.
**Cost:** The parts cannot be scaled separately. We can split them later if measurements show a need.

### D-003: PostgreSQL is the source of truth and Qdrant is an index

**Choice:** Store policy text and metadata in PostgreSQL. Store a searchable copy in Qdrant.
**Why:** If the two disagree, there is a clear winner, and the index can be rebuilt.
**Cost:** Indexing can lag behind publishing, so passages are checked again after search.

### D-004: Apply the policy in force when the investigation runs

**Owner decision:** This is an explicit Northstar Commerce business rule, not a technical default.

**Choice:** Select policy versions by the investigation's `as_of` time, not the order date.
**Why:** These policies tell staff how to work now.
**Cost:** The same order can get a different answer after a policy changes. Keeping `as_of` and the version makes this explainable. A future policy about customer entitlements might need the order date instead.

### D-005: Code decides eligibility and the model explains it

**Choice:** Code counts business days, checks payment and detects conflicts. The model cannot override it.
**Why:** Date arithmetic and permissions need the same answer every time.
**Cost:** Key policy values are stored twice: in the text and in `rule_parameters`. They could drift apart, so an admin must confirm both when publishing. A new kind of rule needs a code change.

### D-006: Approvals live in PostgreSQL, not in the LangGraph workflow

**Choice:** The LangGraph workflow ends after it saves a draft. Approval and execution are ordinary services.
**Why:** An approval is a business record that must survive restarts, upgrades and workflow changes. It should also be easy to query and audit.
**Cost:** We do not use LangGraph's pause-and-resume approach for human approval. This workflow is simple enough to write without LangGraph, so we keep its steps as plain functions that could run without it.

### D-007: Separate the person who proposes from the person who approves

**Owner decision:** Approval requires the Reviewer role, and admins do not approve.

**Choice:** Agents propose, reviewers approve, and admins do neither. The self-approval check compares user IDs, because one person's role can change.
**Why:** A second person can catch mistakes, and no role holds every power.
**Cost:** Even a demo needs at least two users.

### D-008: Keep the write tool away from the model

**Choice:** Only the ticket executor can call the write tool, using a separate credential.
**Why:** A prompt injection cannot use a tool that the model does not have.
**Cost:** This is less flexible than an autonomous agent. That is intended.

### D-009: Use two protections against duplicate tickets

**Owner decision:** This replaces the earlier limit of one open ticket for each order.

**Choice:** Use an idempotency key for repeated requests. Separately, allow one open ticket for each organization, order and investigation type. Unique constraints in the ticket database [settle concurrent requests](architecture.md#concurrent-ticket-requests).
**Why:** A key cannot stop two agents from proposing the same work separately. Including the type means that two real problems with one order can both be investigated.
**Cost:** One order can have two open tickets, so staff must check whether they are related.

### D-010: Each service owns its contracts

**Choice:** The API owns its Pydantic contracts and the simulator owns its tool schemas. TypeScript types are generated from OpenAPI. There is no shared package.
**Why:** The simulator represents another team's system, which would not share our code.
**Cost:** A few fields are defined twice. Contract checks between the API and simulator should find mismatches.

### D-011: Store evidence as it was at the time

**Choice:** Save the cited value or quotation with each investigation.
**Why:** Later record changes must not rewrite the reason for a past decision.
**Cost:** It uses more storage and needs a retention rule before real data is ever used.

### D-012: Keep held-out answers outside the repository

**Owner decision:** The project owner controls all held-out material.

**Choice:** Store only a version, count and hash in the repository. A later runner reads the cases from an [external path](evaluation-plan.md#external-input-path).
**Why:** Coding assistants can read repository files, so answers stored here would not stay hidden.
**Cost:** Someone must manage a separate private location.

### D-013: Proposals expire, and changed facts invalidate them

**Owner decision.**

**Choice:** A proposal lasts 24 hours by default, and the limit is configurable. Expired proposals need a new investigation. So do proposals whose [material facts](product-requirements.md#8-approval-lifecycle) changed.
**Why:** A reviewer should approve a ticket based on facts that are still true.
**Cost:** A harmless change, such as a new carrier scan, also forces a new investigation. We prefer that to guessing which changes matter.

### D-014: Use row-level security as a second barrier

**Choice:** Keep the organization filter in every API query, and enforce the same rule in PostgreSQL. This resolves T-03.
**Why:** One forgotten filter should not expose another company's data.
**Cost:** Every transaction must set its organization first. A query that forgets this returns nothing, which is safe but can be confusing to debug.

### D-015: Use synchronous database access

**Choice:** Use ordinary synchronous SQLAlchemy sessions with explicit transactions.
**Why:** It is easier to read and debug, and the local foundation has no need for high concurrency. A response is sent only after its transaction commits.
**Cost:** Each request holds a worker thread while it waits. Long model calls in G4 may need a different approach.

### D-016: Send browser requests through the web application

**Choice:** The browser uses one address, and Next.js forwards `/api` requests to the API.
**Why:** The session cookie stays on one site, and no cross-origin access is needed.
**Cost:** The API address is fixed when the web image is built.

### D-017: Pinned versions for G1

Versions were checked on 2026-12-28 against the official package registries, Docker Hub and release schedules. This resolves T-01 and T-02. Lock files pin every indirect dependency.

| Component | Version | Reason |
|---|---|---|
| Python | 3.14.11 | Supported until October 2030, and past its first releases |
| Node.js | 24.24.0 LTS | Supported until April 2028 |
| PostgreSQL | 18.7 | Supported until November 2030. Version 19 had only its first release. |
| FastAPI / Pydantic | 0.169.1 / 2.14.4 | Current releases |
| SQLAlchemy / Alembic / Psycopg | 2.1.10 / 1.20.1 / 3.3.11 | Current releases |
| Next.js / React | 16.5.3 / 19.3.1 | Current releases. Next.js needs Node.js 20.9 or later. |
| TypeScript | 5.9.3 | Not the newest. `openapi-typescript` 7.13.0 needs version 5, and `eslint-config-next` does not accept 6.1 or later. |
| ESLint | 10.17.0 | Version 9 is no longer supported. Some plugins inside `eslint-config-next` do not list version 10 yet, so npm shows a warning during installation. Linting works. |
| pytest / httpx2 / Playwright | 9.2.0 / 2.18.2 / 1.66.1 | Current releases. Starlette's test client asks for `httpx2`. |
| python-multipart | 0.0.37 | Added in G2. FastAPI needs it to read uploaded files. |
| Qdrant | 1.21.0 | Added in G3. The image is pinned by digest, and runs without root. |
| qdrant-client | 1.21.0 | Added in G3. Same version as the server. |
| ONNX Runtime | 1.32.0 | Added in G3. Runs the model on the CPU without PyTorch. Its usage reports are switched off. |
| tokenizers | 1.0.1 | Added in G3. |
| NumPy | 2.5.5 | Added in G3. ONNX Runtime needs it. |
| Package managers | uv 0.13.6 and npm | Both create lock files. npm comes with Node.js, so nothing extra is needed. |

### D-018: Upload as a draft, then publish

**Choice:** An upload is a draft until an admin publishes it. Publishing ends an earlier open-ended version, and refuses any other overlap.
**Why:** An admin can check the text, dates and passages first. The system never has to guess which of two versions applies.
**Cost:** Publishing takes two steps, and the admin must sometimes fix dates by uploading again.

### D-019: Start with PostgreSQL full-text search

**Choice:** Use PostgreSQL for keyword search now, behind a small interface. This is the baseline for T-05.
**Why:** It needs no new service, and it keeps the access rules and the text in one place. A better method must now beat a measured result.
**Cost:** It misses questions that use different words from the policy, as the [baseline](evaluation-plan.md#9-retrieval-baseline) shows.

### D-020: Require half of the search words

**Choice:** A passage must contain at least half of the distinct search words.
**Why:** Requiring all of them fails on full questions. Requiring only one returns weak matches for questions that no policy answers.
**Cost:** Half is a reasonable starting point, not a tuned value. The evaluation reports all three options.

### D-021: Record a case's creator and assignee separately

**Choice:** `created_by` is empty for cases that the system created, and `assigned_to` names the agent. The migration corrected sample cases by reading the audit trail, and did not change any audit event.
**Why:** The case page named Avery as creator, while the audit trail correctly said that the system created the sample cases.
**Cost:** Screens must handle a case without a human creator. Changing the assignee is not possible yet.

### D-022: Use bge-small-en-v1.5 as the embedding model

**Choice:** `BAAI/bge-small-en-v1.5`, revision `5c38ec7c405ec4b44b94cc5a9bb96e735b38267a`, in the ONNX format that its authors publish.

We compared four established small English models, using their model cards and published files on 2026-12-28. We downloaded and ran only the chosen one.

| Model | Licence | ONNX file | Input limit | Text that must be added |
|---|---|---:|---|---|
| **BAAI/bge-small-en-v1.5** | MIT | 133 MB | 512 tokens | Queries: optional instruction |
| sentence-transformers/all-MiniLM-L6-v2 | Apache 2.0 | 90 MB | 256 word pieces | None |
| Snowflake/snowflake-arctic-embed-s | Apache 2.0 | 133 MB | 512 tokens | Queries: prefix |
| intfloat/e5-small-v2 | MIT | 133 MB | 512 tokens | Queries and passages: prefix |

**Why:** It is made for finding passages with short queries. Our passages have up to 1,200 characters, which can be more than the 256 word pieces that MiniLM reads. Only queries need extra text, so there is less to get wrong than with e5. Its ONNX file runs on a CPU without PyTorch and without code from the model repository. Arctic would also have been a reasonable choice.
**Cost:** It reads only English. The other models were not tested, so we do not claim that this one is the best. Very dense text can pass 512 tokens; the indexer counts such passages.

### D-023: Hybrid search is the default

**Choice:** Join Qdrant's BM25 and semantic results with reciprocal rank fusion. Keep full-text search as an alternative that needs only PostgreSQL.
**Why:** Later milestones will give the first few passages to a model, so finding the right passage in the first 5 matters most. Hybrid had the best Recall@5 on both [query sets](evaluation-plan.md#10-comparison-of-search-methods). BM25 also protects searches for exact names and codes.
**Cost:** The lead over semantic search is about one query, and semantic search ranked the first result better. Hybrid also returns passages when no policy has the answer. The default is one constant, so it is easy to change.

### D-024: No reranker yet

**Choice:** Do not add a reranker or a score threshold in G3.
**Why:** Hybrid search already had the right passage in the first 5 for almost every answerable query. The larger problem is recognizing that no policy has an answer. The development scores overlap too much for a threshold.
**Cost:** Some good passages are not first. Review this after the live evaluation, when we can measure the effect on answers.

### D-025: A separate indexer, and no answer while the index is behind

**Choice:** A small process copies published policies to Qdrant. BM25, semantic and hybrid search refuse to answer while a version that they need is not ready.
**Why:** Publishing stays fast and works even if Qdrant is down. A missing current policy could mislead staff, so a clear "try again" is safer than an incomplete list.
**Cost:** Two more containers, and the model is loaded twice, once for queries and once for indexing. After publishing, search by meaning waits for a few seconds.

### D-026: Recommend Claude Haiku 5.5, and test it before use

**Replaced by D-036 and D-037.** The paid evaluation is cancelled. This entry stays as a record.

**Choice:** `claude-haiku-5-5` is the primary candidate. It is used only by the evaluation runner, and only after the owner approves the cost. There is no fallback to another model.

We compared three small models from official documentation on 2026-12-28. **We ran none of them.**

| | Claude Haiku 5.5 | GPT-6 Luna | Gemini 3.5 Flash-Lite |
|---|---|---|---|
| Model ID | `claude-haiku-5-5` | `gpt-6-luna` | `gemini-3.5-flash-lite` |
| Input / output, USD per million tokens | 0.10 / 0.50 | 0.10 / 0.50 | 0.30 / 2.50 |
| Structured output / tool calling | Yes / yes | Yes / yes | Yes / yes |
| Free API tier | No. Smallest credit purchase is $5. | No | Yes, but Google may use that content and have people read it |
| Training on paid API data by default | No | No | No |
| Provider keeps data for | Up to 30 days | Up to 30 days in abuse logs. Stored responses also 30 days unless turned off. | A limited time, for abuse detection |
| Published support | Not retired before 7 October 2027 | Listed as the latest version | Stable, no end date given |

The Claude and GPT prices are for prompts up to 100,000 and 272,000 tokens. Ours have about 3,000. Sources: Anthropic [prices](https://platform.claude.com/docs/en/about-claude/pricing), [model](https://platform.claude.com/docs/en/models/haiku-5-5/overview) and [data](https://platform.claude.com/docs/en/manage-claude/api-and-data-retention); OpenAI [prices](https://developers.openai.com/api/docs/pricing), [model](https://developers.openai.com/api/docs/models/gpt-6-luna) and [data](https://developers.openai.com/api/docs/guides/your-data); Google [prices](https://aistudio.google.com/docs/pricing), [model](https://aistudio.google.com/docs/models/gemini-3.5-flash-lite) and [terms](https://aistudio.google.com/docs/terms).

**Why:** It shares the lowest price, enforces our output schema, supports the tool calls that later milestones need, and has a published earliest retirement date.
**Conflict of interest:** Claude, an Anthropic model, wrote this comparison. The published facts do not show that Haiku answers better than Luna. The interface and the cases are neutral, so the owner can add an adapter for Luna and run the same test.
**Cost:** One more dependency. A small model may miss conditions or conflicts. If it does, test `claude-sonnet-5-6` (2.00 / 10.00) next, instead of loosening the checks.

### D-027: The application cannot select a live model yet

**Choice:** `RESOLVEOPS_GENERATION_PROVIDER` accepts only `none` (default) and `demo`. Demo mode works only in development, and every result is labelled.
**Why:** A real model should not answer staff before its results have been reviewed. A wrong setting cannot cause a cost.
**Cost:** Connecting the model later needs a small, reviewed code change.

### D-028: Accept the whole output or nothing

**Choice:** If one citation, quotation or rule is wrong, the whole answer is rejected. It is not repaired and not requested again automatically. This replaces the single retry in the G0 design.
**Why:** Removing one wrong statement could hide a condition or an exception. A silent retry hides how often the model fails.
**Cost:** Some mostly good answers will be lost. The evaluation counts them.

### D-029: Decide answerability by reading, not by score

**Choice:** The model must return `insufficient_evidence` when the passages do not answer the question. There is no similarity threshold.
**Why:** In G3, the scores of answerable and unanswerable questions overlapped.
**Cost:** This depends on the model, so it is unproven until the live evaluation.

### D-030: Discard an answer if any readable policy changed

**Choice:** After generation, the API compares every policy version that the user may read with the list from before the search. Any difference discards the answer.
**Why:** A new policy can change an answer even if the answer did not use it.
**Cost:** An unrelated change can also discard an answer. The user asks again.

### D-031: Saved answers are private and have an end date

**Choice:** Only the person who asked can open an answer. It is deleted after 30 days by default. It also closes if the person loses access to any passage behind it. Admins see an audit event without the question or answer.
**Why:** Questions can contain personal details, but a person should be able to return to the evidence.
**Cost:** Nobody can review a colleague's answers. Deletion runs when anyone asks a new question; until then, an expired answer is hidden but still stored.

### D-032: The API closes each connection after its response

**Choice:** The API sends `Connection: close`, so the web server opens a new connection for each request.
**Why:** The web server reuses idle connections without a time limit, and Next.js has no setting for this. Uvicorn closes them after 5 seconds. A request sent at that moment was lost, and the user saw "The service could not be reached". A longer time limit would only move the problem.
**Cost:** One extra connection for each request. Inside one computer this is very small. Check it again before a cloud deployment.

### D-033: Paid requests are reserved in a permanent ledger

**Now used for free requests.** The paid run is cancelled (D-036). The free runner keeps the same kind of ledger, with an amount of 0.

**Choice:** Before each paid request, the evaluation runner writes its highest possible cost to a file. Reservations are never given back, and failed requests count. The requests are frozen, and a person reviews three smoke cases before the rest.
**Why:** A limit that is only in memory starts again at zero after a crash. A small first stage finds a wrong key or a wrong assumption for about one cent.
**Cost:** The ledger shows more than was really spent. A failure can use up a request, so the last case may not run. The highest cost depends on an assumption about tokens that the API adds. If it is wrong, one request can cost more than its reservation before the run stops.

### D-034: A repeated request finds the first record

**Choice:** The web application sends one key for each submission (`Idempotency-Key`). The API makes the ID of a new case or answer from the user and this key, so a repeat returns the first record. The same key with different content is refused.
**Why:** We measured that Chromium sends a POST again by itself if a reused connection breaks, even if the first one arrived. The user can also select the button again after an error. Uploads were already safe, because the same content returns the existing version.
**Cost:** Creating a case without a key is still allowed for other API clients. Then a repeat cannot be recognised. Questions are stricter, see D-035.

### D-035: A question is reserved in the database before the model is asked

**Choice:** The API stores a reservation for the organization, user and key, and changes it to `sent` just before it asks the model. If any provider is configured, a question without a key is refused with 400 `key_required`. Only one worker can do this, once. If the result is then lost, the user sees that the outcome is unknown, and nothing is sent again automatically. See the [states](architecture.md#one-key-reaches-the-model-at-most-once).
**Why:** Two equal requests at the same moment could both reach the model and cost twice. A lock in memory does not protect against a restart or a second copy of the API. Nobody can promise "exactly once" for an outside service, so we chose "at most once" and say when we do not know.
**Cost:** A crash at the wrong moment loses an answer that may have been paid for, and the user must ask again. After a crash, a repeat can wait up to two minutes. The reservations are kept without an end date, but they are small and hold no text.

### D-036: Spend nothing, and cancel the paid evaluation

**Owner decision:** The project spends nothing. This is a standing rule: no purchases, paid API requests, billing activation, automatic reload or paid cloud resources.

**Choice:** The Haiku evaluation is cancelled before any request was sent. Its code, frozen requests and [runbook](../evaluations/answers/RUNBOOK-paid-cancelled.md) stay as a record, but its `freeze`, `ready` and `live` commands refuse to work. If no free model works, the application stays in its labelled demo mode.
**Why:** The owner decided that a model test is not worth a payment now.
**Cost:** The 21 cases will not be measured for now. The cloud milestone planned paid resources, so it needs a new decision (T-10).

### D-037: Test Gemini Helium on the free tier

**Closed by D-040** after two failed attempts and no answer.

**Choice:** `gemini-helium` answers the three smoke cases, through a small adapter that only `free_eval.py` uses. Only fictional policies and questions are sent.

Free text models in Google's documentation on 2026-12-29. **We ran none of them.**

| | Gemini Helium | Gemini 3.5 Flash-Lite | Gemini 3.8 Flash |
|---|---|---|---|
| Model ID | `gemini-helium` | `gemini-3.5-flash-lite` | `gemini-3.8-flash` |
| Free tier, input and output | Free of charge | Free of charge | Free of charge |
| Structured output | Yes | Yes | Yes |
| Status | Stable, 18 December 2026 | Stable | Stable, "previous-generation" |
| Google recommends it for | Knowledge work and complex everyday tasks | Extraction, translation, lowest latency | Migration to Helium is documented |

`gemini-4-hydrogen`, `gemini-3.6-flash` and `gemini-3.1-flash-lite` are free too. `gemini-4-neon` and `gemini-4-carbon` are not. Sources: [prices](https://aistudio.google.com/docs/pricing), [models](https://aistudio.google.com/docs/models), [choosing a model](https://aistudio.google.com/docs/choosing-a-model), [structured output](https://aistudio.google.com/docs/structured-output), [limits](https://aistudio.google.com/docs/rate-limits), [billing](https://aistudio.google.com/docs/billing) and [terms](https://aistudio.google.com/docs/terms).

**Why:** Our task needs careful reading of conditions and conflicts, not only extraction. Helium is the free model that Google recommends for such work. Google documents every rule in our answer schema except text lengths, which the API ignores. Our own checks still enforce them.
**Interface:** We use `generateContent`. Google calls it "legacy" but fully supported, and recommends its newer Interactions API. That API stores requests by default, and we need none of its features.
**Cost:** Google may use the content and let people read it, so this tier must never receive real company data. The quota for this model is not published. **The runner cannot see whether a project has billing,** so the owner must check it before each run. The free tier is a test, not a decision to use this model for staff. That would need new data terms.

### D-038: One attempt for each free case

**Owner decision:** The free evaluation has exactly three different fictional cases and at most three attempts, for all runs and restarts together.

**Choice:** Each case gets one attempt, ever. A failed or interrupted attempt is used up, and a restart sends only the cases that had none. This replaces the earlier ceiling of six, which let the owner repeat a failed case by hand. The runner also refuses to start if its ledger lacks entries that were committed before.
**Why:** The limit is easy to check, and an unknown outcome can never lead to a second request.
**Cost:** A wrong key, a used-up quota or a lost connection costs a case for good. After three failures the evaluation is over without a result, and more needs a new decision. The ledger belongs to one copy of the repository, and only its committed entries are protected against deletion.

### D-039: Keep the safe details of a failed request

**What happened:** On 2026-12-29 the first attempt (`answer-threshold`) failed with `provider_error`. The adapter gives this code only for an HTTP status of 500 or higher, but it did not keep the number. The attempt stays used.

**Choice:** The ledger and the screen now show the HTTP status, Google's error status, reason, quota name and waiting time, the type of a network error, or how a reply was unusable. Only values with the form of a Google constant are kept, never the text of a message. The request itself did not change.
**Changing frozen code:** After the first request, `freeze` may record a new version of `free_eval.py` and `gemini_provider.py` only. The questions, the three requests, the limit and the files that judge the answers must be the same as before, otherwise it refuses. The number of attempts never changes.
**Why:** Without the number, a temporary overload (503) looks the same as an internal error (500) that our request may cause. With two attempts left, the next failure must explain itself.
**Cost:** The runner is no longer the version of the first attempt. The ledger records the commit of each run, so the difference is visible.

### D-040: Close the Gemini evaluation

**Owner decision:** Stop after the second failure. The third attempt is not used.

| Case | Final state |
|---|---|
| `answer-threshold` | Failed with a server error. The exact HTTP status is unknown. |
| `none-parking` | Failed with HTTP 503 `UNAVAILABLE` |
| `conflict-lamp` | Not attempted |

**Gemini gave no answer, so its answer quality is unverified.** The two failures say something about the free service on that day, and nothing about the model.
**Choice:** The ledger got one more entry that closes it. The runner now refuses `freeze`, `ready` and `live`. The earlier entries, the frozen requests and the code stay. `frozen-gemini.json` describes the version of the last attempt in the private history, not the current files.

### D-041: Use Granite 4.2 8B on this Mac

**Choice:** `granite-4.2-8b` from Hugging Face, in IBM's own `Q4_K_M` file, run by llama.cpp. For now only `local_eval.py` can use it. When this was decided, no model had been downloaded or run.

We compared two models from official pages on 2026-12-29:

| | Granite 4.2 8B | Qwen3.5 4B |
|---|---|---|
| Licence | Apache 2.0 | Apache 2.0 |
| File made by | [IBM itself](https://huggingface.co/ibm-granite/granite-4.2-8b-GGUF) | [The llama.cpp project](https://huggingface.co/ggml-org/Qwen3.5-4B-GGUF), converted automatically |
| Download, and estimated memory | 5.35 GB, about 6.6 GiB | 3.03 GB, about 3.5 GiB |
| Following precise instructions (IFBench) | 79.3 | 59.2 |
| Knowledge (MMLU-Pro) | 74.0 | 79.1 |
| Trained for structured output | [Yes, stated](https://huggingface.co/ibm-granite/granite-4.2-8b) | [Not stated](https://huggingface.co/Qwen/Qwen3.5-4B) |
| Recommended settings | No penalty for repeated words | A strong one, which works against exact quotations. We turned it off. |

Each maker measured its own model, so the scores are not strictly comparable. They were probably measured with thinking on and without compression. We use neither. **Neither page reports how well the model cites sources.** Only our own cases can show that.

**Why:** Our task is to follow strict rules and copy quotations exactly. Knowledge matters less, because the answer must come from the passages.
**Why llama.cpp:** Its server can force the output into a [JSON schema](https://github.com/ggml-org/llama.cpp/blob/master/grammars/README.md), works on Apple graphics processors and has an MIT licence. It does not show the schema to the model, so our adapter adds it to the instructions. The forced version has no text lengths, because they could exceed llama.cpp's limit. `answers.py` still checks them.
**Safety:** The adapter can reach only this computer. A model must be named, and nothing replaces it. The runner compares the hash of the file, and asks the server which file it has open.
**Cost:** 6.6 GiB is much on a Mac with 16 GB, so Docker and the browser must stay small during a run. Thinking is off to save time, which may make conflicts harder to see. Forcing a schema guarantees the form, not the truth.

### D-042: Code writes the notes and guards the conditions

**Owner decisions** after the Granite evaluation: hidden instructions must never control the model, eligibility must include all conditions, yes-or-no questions get a direct answer, lists of records are complete, and restricted information is neither shown nor implied. 20 to 30 seconds is acceptable for an asynchronous prototype.

**Choice:** The answer contract is now `policy-answer/v2`.

| Problem | What code does now |
|---|---|
| Text for an AI inside a policy | Its whole paragraph is replaced before the model sees it, and cannot be cited. Staff still see the original. |
| Free text without a source | The model can only copy words of the question and choose a kind. Code writes the note. "Limits" are gone. |
| A lost condition | A claim that cites an eligibility rule must name all its conditions. A claim must also keep a "must not" or "unless" that it quotes. |
| No direct answer | `direct_answer` must be yes or no when a yes-or-no question is answered. |
| Incomplete records | Code lists the records for every question about an order. |
| Hints about restricted policies | The note is the same whether no policy exists or the user may not read it. |

**Why:** All serious failures were in text that nobody checked. Better instructions alone would only make them rarer.
**Tested on:** The 63 stored outputs, without a model. 27 and 52 are now refused, and so is 48, which named only one of four conditions. The text of 31 and 40 can no longer be a note. All other claims still pass.
**Cost:** These rules look for words. A new form of attack, or a condition in other words, can pass, and a good answer can be refused. Code checks that a yes or no is present, **not that it is right**. Nobody knows yet how Granite handles the new contract.

### D-043: Eligibility is one pure function

**Choice:** `eligibility.py` decides from the order, payment and delivery records, the policy's threshold and the time. It reads nothing itself, and it always returns all four conditions, met or not. An unavailable source gives `undetermined`, never "no events".
**Why:** D-005 needs a rule that can be tested without a model, a database or a network. The three seed cases give the expected results.
**Our first reading, where the policies were silent,** is replaced by the owner's decisions in D-044.

### D-044: Business rules for investigation tickets

**Owner decisions of 2026-12-30.** They replace the four assumptions of D-043.

| Rule | In the code | In the fictional policies |
|---|---|---|
| A cancelled order is not eligible for a delivery-delay ticket. | `order_cancelled` | `POL-DELAY` v3, section 3 |
| A "delivered" status without a delivered event is undetermined. It is a gap, not a conflict. | `delivery_not_supported` | `POL-DELAY` v3, section 4 |
| A record-conflict ticket needs a policy that explicitly allows it. | `conflict_ticket_allowed`, false unless stated | `POL-DELAY` v3, section 4 |
| A payment hold blocks a ticket type only if the policy explicitly says so. | `blocked_ticket_types` | `POL-HOLD` v2, section 2 |
| A carrier has the parcel only after a confirmed handover, pickup or acceptance. A label is not enough. | `POSSESSION_EVENTS` | `POL-DELAY` v3, section 1 |

**The owner then confirmed four details,** also on 2026-12-30:

| Rule | In the code | In `POL-DELAY` v3 |
|---|---|---|
| A cancelled order gets no record-conflict ticket, unless a future policy explicitly permits it. | `conflict_ticket_when_cancelled`, false in every version | Section 4 says no |
| An order on a payment hold gets one only if the conflict policy explicitly allows it. That `POL-HOLD` does not forbid it is not enough. | `conflict_ticket_during_hold`, false unless stated | Section 4 says yes |
| Facility scans alone do not prove possession, unless their documented meaning is acceptance, pickup or handover. | `POSSESSION_EVENTS` follows the [table of event meanings](data-contracts.md#2-business-records) | Section 1 |
| Missing evidence alone is not a conflict. Two records must disagree. | `records_conflict` | Section 4 |

`POL-HOLD` v2 blocks the carrier-delay ticket. Version 1 forbade every "delivery investigation ticket", so it blocks both types.

**Confirmed by the owner in G7:** version 3 explicitly allows a record-conflict ticket during a hold, but only for a genuine contradiction. Order `NS-1007` has one. Missing evidence or a failed payment is not a contradiction.

**Version 3 was corrected in place.** It had been in no lasting database yet, so no published text changed.

**How the text and the code stay together:** a policy version carries `rule_parameters`, with the values and the sections that state them. Code never reads a rule out of the text. A version without confirmed values never permits a ticket.
**Why new versions:** published text never changes (DOC-1). The new versions start on 2026-12-30. The recorded evaluations keep using the earlier seven versions, so their results stay valid.
**Cost:** An admin must enter the values when publishing ([D-049](#d-049-rule-values-are-confirmed-when-a-policy-is-published)).

### D-045: Plain functions and tables instead of LangGraph and a simulator

**Owner decision:** The workflow uses plain typed Python functions, with interfaces that suit LangGraph later. Approvals are stored in PostgreSQL.

**Choice:** `workflow.py` has three steps: `read_records`, `decide` and `explain`. Each takes values and returns a value. None of them opens a transaction, saves anything or calls a model, so each can become a graph node.

**Our choice:** The order, payment and delivery tools (`records.py`) are typed functions behind one interface. The fictional systems are tables that the API's database role can only read. The separate simulator service and MCP (T-08) are postponed.
**Why:** The access rules, the four lookup results and the workflow are the same behind either connection. A new service would need a new image and add network failures before the rules were proven.
**Cost:** Timeouts and network errors are tested only with replaced tools. MCP stays open for a later milestone. **Replaced for the records by [D-051](#d-051-a-separate-commerce-service-with-its-own-database).** The plain functions stay.

### D-046: One transaction for the approval and its ticket

**Choice:** Approving checks everything again, saves the decision, creates the ticket, changes the case and writes the audit events in one transaction. The proposal and its decision are one row, because a proposal has exactly one decision.

| Risk | Protection in the code | Protection in the database |
|---|---|---|
| Self-approval | Compares user IDs | `decided_by <> proposed_by` |
| Approval by an admin | Only reviewers have `proposal.decide`, and it is read again after the lock | Row policy for decisions and tickets |
| Two tickets for one proposal | A repeat returns the first result | Unique proposal on tickets |
| Two open tickets for the same work | Lock on organization, order and type | Partial unique index |
| A ticket without approval | Only `approve` creates one | Foreign key to a proposal with status `approved` |
| Changed content | Hash of what the reviewer saw | No update right for the content |

**Why:** While the ticket system is a table in the same database, an unknown result cannot happen. This is simpler and safer than a second process.
**Cost:** A real ticket system cannot share a transaction. Then the executor, its own credential and `outcome_unknown` of [architecture section 8](architecture.md#8-creating-the-ticket-reliably) are needed. The API's database role can add tickets, so the separate write credential of D-008 does not exist yet. No model runs in the application, so none can reach it.
**Known gap:** Records can change in the moment between the last check and the commit.

### D-047: Closing is final, and follows one lock order

**The owner decided:** support agents of the organization close tickets, as `resolved`, `duplicate` or `no_action_required`, and close cases. Both need a reason. A case with an open ticket stays open.

**Our choices:**

- A closed ticket never changes again. A closed case can only be reopened ([D-050](#d-050-reopening-moves-the-closure-to-a-history)).
- Closing a ticket leaves its case open. The agent can investigate it again, and a second ticket needs a new proposal and a new approval.
- A case with a waiting proposal cannot be closed. The proposal must first be withdrawn or decided, so that no reviewer decides about a finished case.
- The same person who repeats the same request gets the same answer, and no second audit event. Other values get `already_closed`.
- An earlier closed ticket for the same work is a material fact. A proposal from before it was closed is refused with `facts_changed`.

| Risk | Protection in the code | Protection in the database |
|---|---|---|
| Closed by the wrong role or organization | Permission, read again after the lock | Row policies |
| A case closes while its ticket is created | Every change locks the case first | A trigger on each side. The second one waits. |
| History is changed | No such request exists | Triggers keep closed records, and nobody may delete them |
| No reason or outcome | Checked in the request | Check constraints |

**Cost:** A mistake in a reason cannot be corrected.

### D-048: Reply drafts are fixed sentences and are never stored

**Choice:** Code writes the draft from the current records, with fixed English sentences that follow `POL-COMMS`. The API returns it and keeps nothing. The agent edits and copies it in the browser, and the edited text never leaves the page.

- The records are read again. If they differ from the latest investigation, or a system gives no answer, there is no draft.
- A draft makes no promise and gives no reason for a payment problem. It shows no ticket number, policy, staff name or facility.
- It says "delivered" only if the records agree. It mentions an investigation only while a ticket for the order is open.
- There is no audit event, because nothing is changed or stored.

**Why:** A model could add a fact or a promise. Without stored text, there is no personal data to protect or delete.
**Cost:** The text is plain and does not answer the exact question. Nobody can see later what was sent.

### D-049: Rule values are confirmed when a policy is published

**Choice:** `POL-DELAY` and `POL-HOLD` decide about tickets, so an admin must enter their [rule values](data-contracts.md#policy-document-version) to publish a version. Other policies refuse such values. The values are saved together with the publication, recorded in the audit event, and can never change.

**What is checked:** all values are there and have the right type, each named section exists, and the threshold section contains the number of days. A permission for holds or cancelled orders needs the general permission.
**What is not checked:** whether the text really means this. Only the admin can judge it.
**Two barriers:** the database also refuses such a publication without values, and any later change of them.
**Existing versions stay as they are.** A version without values can still be read and withdrawn, but it permits no ticket. Harborlight's sample policy is one.
**Cost:** The two policy IDs are written in the code. A new policy that decides about tickets needs a code change.

### D-050: Reopening moves the closure to a history

**The owner decided:** a support agent of the organization can reopen a case, with a reason. Old tickets stay closed, and a new one needs a new investigation and a new approval.

**Choice:** The case goes back to `open`. The details of its closure move to the table `case_closures`, with who reopened it, when and why. Rows of this table are only ever added.

- Only a case with status `investigated` can get a proposal. So an investigation from before the reopening is never enough, also not for a reply draft.
- **Idempotency keys now matter.** Before, the same closing request could simply be recognised by its content. After a reopening, a late repeat of the first closing would close the case again. So each closing and reopening remembers its key. A late repeat changes nothing and returns the case as it is now.
- The database refuses to reopen a case whose closure is not in the history, also for the schema owner.

**Cost:** One more table. The migration cannot be undone once a case was reopened, because the history would be lost.

### D-051: A separate commerce service with its own database

**Choice:** `services/commerce` has the fictional orders, payments and delivery events. It offers three read-only tools over MCP (revision 2026-07-28, Streamable HTTP, without sessions). It has its own code, image, database container, roles and networks. The two programs share no code.

**What did not change:** the rules, the workflow, approvals and tickets. They use the same `RecordTools` interface. Approving and creating the ticket is still one transaction in ResolveOps ([D-046](#d-046-one-transaction-for-the-approval-and-its-ticket)).

**How the records moved:**

1. Migration 0011 moves the three old tables to the schema `retired_commerce`. The API's role can no longer read them. Nothing is deleted.
2. A one-time command copies missing rows to the new database and compares all of them. If one differs, it stops and copies nothing.
3. Later, when the owner agrees, a new migration can delete the old tables. Until then, going back is possible.

**When something fails:** no answer within 3 seconds, a refused token, an error or an unknown answer is "unavailable" or "invalid". It is never "not found" or "no events". An investigation is then undetermined, a new case is refused, and a waiting proposal stays waiting. The API does not try again by itself. The user can.

**Cost:** Two more containers. Three calls for each investigation. The records are read while the case is locked, so a silent service can hold one case for about 9 seconds. The API package grew by 36 MB.

### D-052: ResolveOps signs the organization into a short token

**Choice:** Each call has its own token (JWT, HS256), valid for 60 seconds. It is signed with a secret that is used for nothing else, and contains the organization of the user's session. **No tool has an organization argument.**

| Risk | Protection |
|---|---|
| Someone calls the service directly | A valid signature, issuer, audience, scope and short lifetime are required. No port is published. |
| Someone changes the organization | It is part of the signed content |
| ResolveOps signs for an organization that it should not read | The service has its own list of allowed organizations for each client |
| A mistake in a query of the service | Row-level security repeats the organization and the list. The role can only read. |
| A wrong answer from the service | ResolveOps checks the organization and order of every record |
| A web page calls the service through the browser | Unknown `Host` headers are refused |

**Why not OAuth:** it needs a sign-in server. For two services of one owner on one computer, that adds a program and no protection.
**Cost and limits:** both sides know the secret, so whoever steals it from ResolveOps can read the records of all allowed organizations. The service trusts ResolveOps about which user is asking. A copied token works for 60 seconds. Locally the connection is plain HTTP inside a private Docker network. Outside development, the settings require HTTPS. The secret in `compose.yaml` is for local use only, like the passwords there. For a deployment, use a key pair or the identity service of the platform.

### D-053: One request ID, JSON logs and plain metrics

**Choice:** The API already gave each request an ID. Now every log line of the request has it, and the API sends it to the commerce service in the header `X-Request-ID`. That service writes it in its own lines. The audit trail shows the same ID to admins, and an error message of the system shows it as "Reference".

- An ID from a browser is ignored. The commerce service accepts only the exact form, because a free text could forge log lines. Nothing is decided with an ID.
- Each lookup gives one line with the tool, result, cause and time. Each check of a case gives one with its purpose, result and times.
- Six causes are kept apart: too slow, not reachable, access denied, tool error, not configured, and an answer that we do not understand. Staff see a different message for "too slow" and "access denied", because waiting helps only with the first.
- Metrics are at `/metrics` on the API port, in the Prometheus format. They have no organization, user, case or order.

**Why no OpenTelemetry or Prometheus server:** two services and one developer do not need more containers. Both formats can be collected later without a change of the code.
**Cost and limits:** `/metrics` has no sign-in, so it is off unless a setting turns it on. Locally the port is open only to this computer. The numbers start again at zero with each start of the API, and there are no alerts. The indexer and the web server have no request ID.

### D-054: An experimental explanation of the rule, not of the case

**The owner decided:** an experimental interface for a local Granite explanation, in the validated format. Eligibility, authorization and tickets stay in code. No staff use and no new model run yet.

**Choice:** After code has decided, it can ask a model **one fixed question about the policy rule** behind the result. The model gets this question and the policy passages of the investigation. It does not get the order, payment or delivery records, the customer's words, the case or the result.

- The format is `policy-answer/v2` without any change, with the same checks.
- Code knows for each question whether the answer is "yes", "no" or neither. A wrong one is refused.
- An answer that is only partial, or has a number that the policy does not have, is refused too.
- The text is not saved, and no code reads it.
- `RESOLVEOPS_EXPLANATIONS` accepts `off` (default) and `demo`. **Demo is a script that repeats policy sentences. No setting selects Granite.** Only tests with a fake server and the evaluation runner use its adapter.

**Why not explain the whole case:** the model would then need the records, and a wrong sentence about them would look like a finding. The fixed sentences already explain the case. This is the smallest useful step that existing checks cover.
**Cost:** Only six questions. A cancelled order has none: its rule stands in the same passage as the eligibility rule, so the check for lost conditions refuses even a good answer.

## Unresolved technical choices

T-01, T-02 and T-03 were resolved in G1 by D-017 and D-014. T-04, T-05 and T-06 were resolved in G3 by D-022, D-023 and D-024. T-07 has a local candidate in D-041. T-08 was resolved in G8 by D-051 and D-052.

| ID | Choice | How it will be decided | Needed by |
|---|---|---|---|
| T-07 | Generation model and provider | Local candidate in D-041. All 21 cases ran three times. The [report](../evaluations/answers/REPORT-local-granite-4.2-8b.md) advises against connecting it yet. A new evaluation is [incomplete](evaluation-summary.md#second-evaluation-incomplete), with 4 of 123 requests. | Enough free memory |
| T-09 | Managed identity provider | Compare organization support, local development, cost and lock-in | Cloud deployment |
| T-10 | Google Cloud services and region | Review current features, prices and data location. The zero-spending rule (D-036) must be changed first, or a free option found. | Cloud deployment |

## Open questions

No question is open.

Q-07 asked whether the evaluation may use `claude-haiku-5-5` for at most $0.20. The owner's answer is no. The project spends nothing (D-036).

Q-06 asked when to build hybrid search. The owner decided to build it in G3, before generated answers.

The owner answered the five G0 questions:

| ID | Question | Answer | Recorded in |
|---|---|---|---|
| Q-01 | Should admins be able to approve tickets? | No. Only reviewers approve, and never their own proposal. | D-007 |
| Q-02 | How long should a proposal stay valid? | 24 hours by default, and configurable | D-013 |
| Q-03 | Can every agent see every case in their organization? | Yes | [Roles](product-requirements.md#3-roles-and-permissions) |
| Q-04 | Should an order be limited to one open ticket? | No. The limit is one for each organization, order and investigation type. | D-009 |
| Q-05 | Who controls the held-out cases? | The project owner, outside this repository | D-012 |

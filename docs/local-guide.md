# Local guide

How to start ResolveOps AI on your own computer, use each part, solve common problems and run the checks. All data is fictional.

[Start](#start-the-application) | [Accounts](#development-accounts) | [Stop and reset](#stop-restart-and-reset) | [Troubleshooting](#troubleshooting) | [Checks](#run-the-checks)

## Start the application

**You need** [Docker Desktop](https://docs.docker.com/desktop/) with Compose 2 or newer, running, and about 5 GB of free disk space. You need no account, no API key and no language model.

```bash
git clone https://github.com/arkar17/resolveops-ai.git
cd resolveops-ai
docker compose up --build --wait
```

This builds the images, prepares the database, loads the fictional data and waits until everything is healthy. The first start [downloads](#what-the-first-start-downloads) what it needs. After that, nothing is downloaded at run time.

**Check that it works:**

```bash
docker compose ps
curl http://localhost:8000/health/ready
```

Every service is `healthy`, and the second command prints `{"status":"ok"}`. Then follow the [demo script](demo-script.md), or the steps below.

| Address | What it is |
|---|---|
| http://localhost:3000 | Web application |
| http://localhost:8000/docs | API documentation, generated from the code |
| http://localhost:8000/health/ready | API and database readiness |

### What the first start downloads

| From | What | Size on disk |
|---|---|---:|
| Docker Hub | PostgreSQL | 700 MB |
| Docker Hub | Qdrant | 300 MB |
| Docker Hub | Python and Node.js, to build and run the application | 560 MB |
| GitHub | The tool `uv`, only for the build | 56 MB |
| PyPI and npm | The packages in the lock files | 400 MB or more |
| Hugging Face | The embedding model `BAAI/bge-small-en-v1.5` for policy search, with checked hashes | 134 MB |

The sizes are rounded, and were measured on a Mac with Apple silicon. The download itself is smaller. The build cache needs more space, so keep about 5 GB free. **No language model is downloaded.** The time depends on your connection, and was not measured.

### Development accounts

Choose an account on the sign-in page. There are no passwords, and every person is fictional.

| Name | Organization | Role | Can do now |
|---|---|---|---|
| Avery Lin | Northstar Commerce | Support Agent | Create, investigate, close and reopen cases, propose and close tickets, copy reply drafts, search policies, and ask policy questions |
| Rowan Hale | Northstar Commerce | Reviewer | View cases, approve or reject tickets, and search policies including the reviewer guide |
| Morgan Reyes | Northstar Commerce | Admin | View cases, proposals and the whole audit trail, and manage policies. Cannot approve. |
| Jamie Okoro | Harborlight Goods | Support Agent | Create, investigate, close and reopen Harborlight cases, and search Harborlight policies |
| Sam Whitlock | Harborlight Goods | Admin | View Harborlight cases and audit trail, and manage its policies |

To see organization isolation, sign in as Jamie Okoro and open http://localhost:3000/cases/case_0001. It belongs to Northstar, so the page says "Not found".

Development sign-in works only when `RESOLVEOPS_ENV=development` and `RESOLVEOPS_DEV_AUTH_ENABLED=true` are both set, as in `compose.yaml`. The API refuses to start if it is enabled in any other mode. The ports accept connections only from this computer.

### Stop, restart and reset

| Goal | Command | Data |
|---|---|---|
| Stop | `docker compose down` | Kept |
| Start again | `docker compose up --build --wait` | Kept |
| **Delete all local data** | `docker compose down --volumes` | **Permanently deleted** |

Starting again reapplies migrations and seed data safely. It never overwrites existing cases or policies.

### Investigate an order and approve a ticket

1. Sign in as **Avery Lin** and open the case of order **NS-1001**. Select **Run investigation**.
2. Read the findings. Each link leads to its evidence, and a policy link opens the exact version.
3. Check the ticket summary and select **Propose ticket**.
4. Sign out, and sign in as **Rowan Hale**. Open **Approvals**, then the proposal, and select **Approve and create ticket**.
5. Sign in as Avery again and open the case. **Write reply draft** gives a text that you can edit and copy. It is not saved, and nothing is sent.
6. Under **Tickets**, choose an outcome, give a reason and select **Close ticket**. Then close the case, or investigate it again.
7. A closed case can be reopened with a reason. Its history stays, its tickets stay closed, and a new ticket needs a new investigation and a new approval.

A proposal lasts 24 hours. The API setting `RESOLVEOPS_PROPOSAL_TTL_HOURS` changes this for new proposals. If a record or policy changes before the approval, no ticket is created and a new investigation is needed.

These orders show the other rules. Create a case for the ones without a sample case:

| Order | Situation | Result |
|---|---|---|
| NS-1002 | Payment not captured | No ticket |
| NS-1003 | Delivered, then scanned again | Record-conflict ticket permitted |
| NS-1004 | Cancelled | No ticket |
| NS-1005 | "Delivered" without a delivered event | Cannot be decided |
| NS-1006 | Only a shipping label | No ticket |
| NS-1007 | On hold, with conflicting records | Record-conflict ticket permitted, because `POL-DELAY` v3 explicitly allows it during a hold |

`POL-DELAY` and `POL-HOLD` decide about tickets. When an admin publishes a new version of one, the page asks for its rule values, such as the number of business days. Code uses only these values, so they must say the same as the text.

### Policy documents

An admin can upload a UTF-8 `.md`, `.markdown` or `.txt` file of up to 256 KiB in **Knowledge**. It becomes a draft, and search uses it only after the admin publishes it. Search by meaning is ready a few seconds later. A version cannot be edited; upload a new version instead. You can try it with [docs/samples/gift-wrapping.md](samples/gift-wrapping.md).

### Ask a policy question

Open **Ask**. By default no model is connected. To see scripted examples of each result, start the application in demo mode:

```bash
GENERATION_PROVIDER=demo docker compose up --build --wait
```

Every demo result is labelled, and only the listed demo questions work. Start again without `GENERATION_PROVIDER` to leave demo mode. No setting connects a real model to the application. The [evaluation summary](evaluation-summary.md) explains why.

Only you can see your questions. They are deleted after 30 days, or after the number of days in `RESOLVEOPS_ANSWER_RETENTION_DAYS`.

### Search methods and the index

**Hybrid** is the default. In development mode you can also choose semantic, BM25 and full-text search. Hybrid and semantic search show the closest passages even if no policy answers the question.

The `indexer` service keeps the search index up to date, so normally you do nothing. You can also check or rebuild it. Policies are not affected, because the index is only a copy.

```bash
docker compose exec indexer python -m resolveops_api.indexing --status
docker compose exec indexer python -m resolveops_api.indexing            # Repair differences now
docker compose exec indexer python -m resolveops_api.indexing --rebuild  # Empty it and build it again
```

### When the commerce service does not answer

`docker compose stop commerce` shows it. An investigation then says that the records could not be read and permits no ticket. A new case or an approval is refused, and nothing is lost. `docker compose start commerce` brings it back.

### Find a request in the logs

Every answer of the API has an ID in the header `X-Request-ID`, such as `req_` and 24 characters. Admins see it in the **Audit trail**, and a system error shows it as "Reference". This finds the work of both services:

```bash
docker compose logs api commerce | grep req_PASTE_THE_ID
```

Counts and times since the last start are at <http://localhost:8000/metrics>. `resolveops_investigation_duration_seconds` has the time of investigations, and `resolveops_tool_failures_total` has the failed lookups by cause. The page is only on this computer.

### See the experimental rule explanation

```bash
EXPLANATIONS=demo docker compose up --no-build --wait
```

An investigated case then has the section **Rule explanation (experimental)**. The text is scripted, not written by an AI model. Start again without `EXPLANATIONS` to hide it. No setting connects Granite.

### Troubleshooting

| Problem | What to do |
|---|---|
| "Cannot connect to the Docker daemon" | Start Docker Desktop and wait until it is running. |
| "Port is already allocated" | Choose other ports: `WEB_PORT=3001 API_PORT=8001 docker compose up --build --wait` |
| A service is unhealthy | Run `docker compose ps -a`, then `docker compose logs migrate qdrant indexer api web`. |
| Image download prints nothing for a long time | Docker's credential helper may be waiting for a macOS keychain prompt. Look for a hidden dialog, or restart Docker Desktop. |
| Containers stay in "Created" | Restart Docker Desktop. |
| Search says "not available now" | Run `docker compose ps qdrant indexer`. Full-text search still works. |
| "This request origin is not allowed" | Open the application at `localhost` or `127.0.0.1`, using the port in `WEB_PORT`. |

## Run the checks

You need [uv](https://docs.astral.sh/uv/) and Node.js 24.

**API tests** use a temporary in-memory database and search index, not your local data. They start the real commerce service by themselves:

```bash
docker compose --profile test up -d --wait db-test qdrant-test
cd apps/api
uv sync
uv run python -m resolveops_api.fetch_model .models   # Once: 134 MB, with checked hashes
uv run ruff check . ../../evaluations && uv run mypy && uv run pytest
cd ../../services/commerce
uv sync
uv run ruff check . && uv run mypy && uv run pytest
cd ../..
docker compose --profile test rm --stop --force db-test qdrant-test
```

**Web checks:**

```bash
cd apps/web
npm ci
npm run lint && npm run typecheck && npm run build
cd ../..
```

**Browser tests** create cases and policies, so they use a separate copy of the application on other ports, in demo mode. Use a new copy for each run. The last command deletes only that copy.

```bash
GENERATION_PROVIDER=demo EXPLANATIONS=demo WEB_PORT=3100 API_PORT=8100 docker compose -p resolveops-e2e up --build --wait
cd apps/web
npx playwright install chromium
npm run e2e
cd ../..
docker compose -p resolveops-e2e down --volumes
```

Each run keeps its results in its own folder, `apps/web/test-results/<time>/`: `report.json` has the names and errors, and `traces/` has a recording of each failed test. If a test fails, also save the service logs **before** the last command:

```bash
docker compose -p resolveops-e2e logs --timestamps > e2e-services.log
```

### Measure search quality

This uses the temporary test services and the downloaded model, so prepare them as shown above first. It builds its own copy of the sample policies, and makes no external calls.

```bash
cd apps/api
uv run python ../../evaluations/retrieval/compare.py   # Full-text, BM25, semantic and hybrid
uv run python ../../evaluations/retrieval/run.py       # The G2 full-text baseline
cd ../..
```

Add `--write` to replace the recorded results after a deliberate change. The [evaluation plan](evaluation-plan.md#10-comparison-of-search-methods) explains the numbers and their limits.

### Prepare the answer evaluation

A free model on your own computer was evaluated on 21 fictional cases. The [report](../evaluations/answers/REPORT-local-granite-4.2-8b.md) has the results. The model needs a download of 5.35 GB and about 6.6 GiB of memory. The [runbook](../evaluations/answers/RUNBOOK-local.md) has every step.

That run is closed, and used an older answer format. A [new evaluation](../evaluations/policy-answer-v2/RUNBOOK.md) with 41 other cases is **paused after 4 of 123 requests**, because the computer had too little free memory. This checks it without a model:

```bash
cd apps/api
uv run python ../../evaluations/policy-answer-v2/v2_eval.py check
cd ../..
```

The project spends nothing. The paid evaluation is [cancelled](decisions.md#d-036-spend-nothing-and-cancel-the-paid-evaluation), and the free Gemini test is [closed](decisions.md#d-040-close-the-gemini-evaluation) without an answer.

### Update generated files

**After changing an API contract,** regenerate the OpenAPI file and the TypeScript types:

```bash
(cd apps/api && uv run python -m resolveops_api.export_openapi > openapi.json)
(cd apps/web && npm run api-types)
```

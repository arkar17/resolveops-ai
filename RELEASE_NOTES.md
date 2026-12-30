# v0.1.0-proof-of-concept

**Pre-release.** A proof of concept with fictional data, for one computer. Not production-ready.

ResolveOps AI investigates late deliveries of an online shop, shows the evidence for every finding, and creates a ticket only after a second person approves it. **Code decides, people approve, and no language model is connected.**

## What works

- **Investigation:** fixed rules check order, payment and delivery records against the policy versions in force. Each finding links to its source.
- **Policy search, the retrieval half of RAG:** by keywords, by meaning, or both. It returns only passages that the user may read.
- **MCP:** a separate commerce service has three read-only tools. In an outage, the application says that it could not read the records, and permits no ticket.
- **Authorization:** two organizations with separate data and three roles, checked in the API and again in the database
- **Human approval:** a reviewer decides, and never about their own proposal. All facts are checked again. Only one ticket of each type can be open for an order.
- **Audit trail:** each change has a person, a time and a request ID that is also in the logs of both services.
- **Also:** closing and reopening, reply drafts with fixed sentences, policy versions, logs and metrics

## Experimental and disconnected: language models

The generation half of RAG is **not connected**, and no setting connects it. Policy answers and rule explanations show only scripted examples, if you turn them on. IBM Granite 4.2 8B was tried outside the application:

- **First evaluation, older format:** 9 of 60 results had a problem according to an AI review. Automated checks had missed 8 of them.
- **Second evaluation:** incomplete, with 4 of 123 requests. Granite has neither passed nor failed it.

The [evaluation summary](https://github.com/arkar17/resolveops-ai/blob/v0.1.0-proof-of-concept/docs/evaluation-summary.md) has the details and who judged the results.

## Start

You need Docker Desktop and about 5 GB of free disk space.

```bash
git clone --branch v0.1.0-proof-of-concept https://github.com/arkar17/resolveops-ai.git
cd resolveops-ai
docker compose up --build --wait
```

Open <http://localhost:3000>, then follow the [demo script](https://github.com/arkar17/resolveops-ai/blob/v0.1.0-proof-of-concept/docs/demo-script.md). The first start [downloads](https://github.com/arkar17/resolveops-ai/blob/v0.1.0-proof-of-concept/docs/local-guide.md#what-the-first-start-downloads) images, packages and a 134 MB embedding model. It downloads no language model.

## Checks

From a fresh checkout on 2026-12-30:

| Check | Result |
|---|---|
| API and evaluation tools | 499 passed, 8 skipped |
| Commerce service | 44 passed |
| Browser tests, in containers built from the checkout | 23 passed |
| Lint, format, types and web build | Passed |

**Skipped or not done**

- 6 tests in `test_answer_rules.py` replay recorded model outputs, and 2 in `test_free_eval.py` read a closed ledger. These files are private, and all 8 tests pass with them.
- No model was run, and the incomplete evaluation was not continued.
- Docker used cached layers, and the embedding model was copied and its hashes were checked. **A first start with all downloads, on another computer, was not tested.** All tests ran on macOS with Apple silicon.

## Known limits

- Development sign-in without passwords, and example secrets in `compose.yaml`. Do not put it on a public server.
- No deployment, alerts, load test or independent security review
- Tickets are only in the application's own database.
- One developer, with an AI coding assistant, wrote the policies, rules and tests.

## Licence and AI assistance

The code has the [MIT licence](https://github.com/arkar17/resolveops-ai/blob/v0.1.0-proof-of-concept/LICENSE). Downloaded parts keep [their own](https://github.com/arkar17/resolveops-ai/blob/v0.1.0-proof-of-concept/THIRD_PARTY_LICENSES.md). Claude, an AI coding assistant, helped to write the code, tests and documents. The [README](https://github.com/arkar17/resolveops-ai/blob/v0.1.0-proof-of-concept/README.md#ai-assistance) says where else AI was used.

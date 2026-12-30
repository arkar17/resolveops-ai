# ResolveOps AI

**An internal support assistant that investigates late deliveries, shows its evidence, and creates a ticket only after a second person approves it.**

This is a **proof of concept**, made as a portfolio and learning project. The companies, people, orders and policies are fictional. It runs on one computer and is not production-ready. **No language model is connected.** It was [built with AI assistance](#ai-assistance).

![An investigation: each finding links to its record or policy](docs/images/investigation.png)

## The problem

A customer asks: "Where is my order?" The support agent opens the order, payment and delivery systems, looks for the right policy, and decides what to do. Three things go wrong:

- A fact is missed, such as a payment on hold, and the order looks like a carrier delay.
- An old version of a policy is used.
- A ticket is opened that is not needed, or that already exists.

ResolveOps does this work in one place, and shows the source of every statement.

## The main idea

**Code decides. People approve. A language model may only explain.**

A model can be wrong or manipulated by a text that it reads. So eligibility, access and tickets are ordinary, tested code. The application is complete without a language model, and **none is connected today**. The [evaluation summary](docs/evaluation-summary.md) says why.

## What works

| Feature | What it does |
|---|---|
| **Investigation** | Reads the order, payment and delivery records, applies the policy versions in force, and links each finding to its evidence |
| **Missing or conflicting facts** | Says what is unknown, and does not guess. An outage is never shown as "no record". |
| **Human approval** | A support agent proposes a ticket. A reviewer, who is always a different person, decides. |
| **One ticket** | All facts are checked again at the approval. The database permits one open ticket for each order and type. |
| **Roles and organizations** | Each organization sees only its own data. The API and the database both enforce it. |
| **Policy documents** | Versions with dates and readers. A published version never changes. |
| **Policy search** | By keywords, by meaning, or both, with a small embedding model that runs locally |
| **Reply drafts, closing and reopening** | Fixed sentences for the customer that a person copies. Every step is in the audit trail. |
| **Request IDs, logs and metrics** | One ID follows a request through both services |

**Experimental and disconnected:** policy answers and rule explanations written by a language model. The interface and its checks are built. In the application they show only scripted examples, and only if you turn them on. IBM Granite 4.2 8B was tried in a separate local evaluation. No setting connects it to the application.

## Architecture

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

| Topic | How it is done |
|---|---|
| **RAG** (retrieval-augmented generation) | Search finds the policy passages that this user may read. A model would get only these, and code would check its answer and quotations. **The search half works. The generation half is not connected,** so this is not a complete RAG system yet. Investigations do not use RAG. |
| **MCP** (Model Context Protocol) | The commerce service is separate and has only tools that read. Code chooses the tools, not a model. |
| **Authorization** | The API takes the organization and role from the session, never from the browser or a model. For each read, it signs the organization into a token that is valid for 60 seconds. |
| **Human approval** | It is stored in PostgreSQL. Approval, ticket and audit event succeed or fail together. |
| **Audit trail** | Each change has a person, a time and a request ID. The application's database role can add events, but not change or delete them. |

More: [Architecture](docs/architecture.md) and [Decisions](docs/decisions.md), with the reason and cost of each choice.

## Run it locally

You need [Docker Desktop](https://docs.docker.com/desktop/), running, and about 5 GB of free disk space. No account, key or language model is needed.

```bash
git clone https://github.com/arkar17/resolveops-ai.git
cd resolveops-ai
docker compose up --build --wait
```

The first start needs the internet and takes longer, because it [downloads](docs/local-guide.md#what-the-first-start-downloads) images, packages and a 134 MB embedding model for search.

Open <http://localhost:3000> and choose **Avery Lin** (Support Agent) or **Rowan Hale** (Reviewer). There are no passwords, because this sign-in is only for development.

- [Demo script](docs/demo-script.md): five minutes, with an approval, a prevented duplicate and an outage
- [Local guide](docs/local-guide.md): accounts, reset, every feature, troubleshooting and checks

## How it was checked

| Part | Result | What it means |
|---|---|---|
| Rules, access, approvals, tickets | 543 automated tests pass, 499 for the API and evaluation tools and 44 for the commerce service. 8 more are skipped, because they need private results. | Fixed behaviour. The same input gives the same result. |
| Browser | 23 tests pass | The main journeys work in the real containers. |
| Policy search | On 26 small test questions with an answer, the default search had 29 of the 30 relevant passages in its first five results | A development result, not a promise for real questions |
| Language model | A first test found serious mistakes. A second one is **incomplete, 4 of 123**. | **No claim about quality.** Not connected. |

The [evaluation summary](docs/evaluation-summary.md) has the numbers, who judged them, and their limits.

## Known limits

- All data is fictional, and one developer wrote the policies, rules and tests.
- Sign-in is for development only. There is no real identity provider, and nothing is deployed.
- Tickets are in the application's own database, not in a real ticket system.
- There are no alerts, no load tests and no independent security review.

## Technology

Next.js, React and TypeScript. Python, FastAPI, Pydantic, SQLAlchemy and Alembic. PostgreSQL with row-level security. Qdrant, and the embedding model `BAAI/bge-small-en-v1.5` with ONNX Runtime. MCP Python SDK. Docker Compose, pytest and Playwright.

## Documents

| Document | What it answers |
|---|---|
| [Local guide](docs/local-guide.md) | How do I start, use, reset and test it? |
| [Demo script](docs/demo-script.md) | What do I show in five minutes? |
| [Evaluation summary](docs/evaluation-summary.md) | What is proven, and what is not? |
| [Product requirements](docs/product-requirements.md) | Who is this for, what must it do, and what is excluded? |
| [Architecture](docs/architecture.md) | How do the parts fit together, and where is access checked? |
| [Data contracts](docs/data-contracts.md) | What does each record look like, and what is the seed data? |
| [Evaluation plan](docs/evaluation-plan.md) | How is each part measured? |
| [Implementation plan](docs/implementation-plan.md) | What was built, and in what order? |
| [Decisions](docs/decisions.md) | What was decided, why, and what is still open? |
| [Release notes](RELEASE_NOTES.md) | What is in this version, and what is missing? |
| [Third-party licences](THIRD_PARTY_LICENSES.md) | Which licences do the libraries, images and models have? |

## About this repository

This is a cleaned copy of a private repository. Its history, the raw outputs of the language model, the review records and the internal progress reports are not included. The findings are in the [evaluation summary](docs/evaluation-summary.md). Some documents name project steps such as "G5" or "G10". They are the milestones of the [implementation plan](docs/implementation-plan.md).

The passwords and the signing secret in `compose.yaml` are examples for local use only. Never use them anywhere else.

## AI assistance

- **Code, tests and documents:** written with Claude, an AI coding assistant, under the direction of the owner. The owner made the decisions about business rules, scope and spending.
- **First model evaluation:** an AI judged 60 of the 63 results.
- **Second model evaluation:** the owner labelled the four results with help from ChatGPT. No independent person has reviewed the model results.
- **In the running application:** no language model. Only the small embedding model for policy search.

## Licence

The code and documents of this repository have the [MIT licence](LICENSE). The libraries, images and models that it downloads keep their own [licences](THIRD_PARTY_LICENSES.md).

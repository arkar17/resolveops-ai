# Cancelled: paid answer evaluation

**Status: cancelled on 2026-12-29, never run. Do not follow this document.** The spending limit is now zero, see [D-036](../../docs/decisions.md#d-036-spend-nothing-and-cancel-the-paid-evaluation). No request was sent and nothing was spent. Use the [free runbook](RUNBOOK.md) instead.

The text below is a record of the plan. Its `freeze`, `ready` and `live` commands now refuse to work. [frozen.json](frozen.json) is also a record. It matches the files at that time, not the current ones.

## What it does

It asks `claude-haiku-5-5` the 21 fictional questions in [dev-cases.json](dev-cases.json), three times each. It sends the question, up to 8 fictional policy passages and the instructions. It sends no accounts, local data or held-out cases.

The policies are loaded into a temporary database and index, so your local application is not used or changed.

There are two stages:

| Stage | Requests | Highest possible cost |
|---|---:|---:|
| **Smoke:** `answer-threshold` (has an answer), `none-parking` (has none) and `conflict-lamp` (two policies conflict), once each | 3 | $0.0092 |
| **Rest:** everything else | 60 | $0.1822 |
| **Total** | **63** | **$0.1914** |

The rest starts only after the smoke stage has worked and a person has reviewed it.

## Ceilings

**$0.20 is a calculated limit, not a guarantee.** It is safe only if the API adds at most 3,000 input tokens to each request. We learn the real number only after a request has finished. So a request can cost more than its reservation, and the total can then pass $0.20 by that difference. The runner stops after that request and refuses to continue, even after a restart.

For scale: the 63 requests reserve $0.1914, so $0.0086 is left. That pays for about 86,000 unexpected input tokens in total. Each unexpected 1,000 tokens cost $0.0001.

| | Ceiling for the whole evaluation |
|---|---:|
| Requests, including failed ones | **63** |
| Spending | **$0.20** |

The likely cost is about $0.04. That assumes 3 bytes for each token and 700 output tokens, which are guesses until the first run. The smallest credit purchase at Anthropic is $5. Taxes are not included.

### How the highest cost is calculated

Facts from the official [price](https://platform.claude.com/docs/en/about-claude/pricing), [model](https://platform.claude.com/docs/en/models/haiku-5-5/overview), [thinking](https://platform.claude.com/docs/en/build-with-claude/thinking/pricing) and [location](https://platform.claude.com/docs/en/manage-claude/data-residency) pages, read on 2026-12-28:

| | Value |
|---|---|
| Model ID | `claude-haiku-5-5` |
| Price for prompts of up to 100,000 tokens | $0.10 for a million input tokens, $0.50 for a million output tokens |
| Price above 100,000 tokens | $0.50 and $2.50. The runner refuses such a prompt. |
| Model limits | 1,000,000 tokens of context and 128,000 of output |
| Our output limit | 4,096 tokens. This is a hard limit that includes thinking. |
| US-only processing | Costs 10% more, so every request asks for `global` |

For one request: `(size of the request in bytes + 3,000) × $0.0000001 + 4,096 × $0.0000005`.

- A token is at least one byte, so the size in bytes is an upper limit. The largest request counts as 10,383 tokens and costs at most $0.0031.
- **The 3,000 tokens are an assumption.** Anthropic adds its own instructions for JSON output and thinking, and does not publish their size. The smoke stage shows the real number.

### How the ceilings are kept

- Before each request, the runner writes its highest cost to `results/ledger.jsonl` and waits until it is on disk. Only then does it send the request.
- **A reservation is never given back,** not after a failure, a crash or a cheaper answer. Both stages and all restarts share one ledger.
- The run stops before a request that would pass a ceiling. Two runs cannot use the ledger at the same time.
- There are no automatic retries, redirects or other models. Any technical failure stops the run.
- The model, all 21 requests and the files that judge the answers are fixed in [frozen.json](frozen.json). A different request is not sent. Nothing can be frozen again after the first request.

### Spending controls at Anthropic

Our ledger cannot stop a mistake in our own code, so also use the controls in the Claude Console. Official pages, read on 2026-12-28:

| Control | What is published | What is **not** published |
|---|---|---|
| **Prepaid credits** | The smallest purchase is [$5](https://platform.claude.com/docs/en/about-claude/pricing). They [cannot be refunded and expire after one year](https://support.claude.com/en/articles/8977456-how-do-i-pay-for-my-claude-api-usage). Without credits, the API stops. | Whether the balance can go a little below zero |
| **Automatic reload** | [Buys more credits](https://support.claude.com/en/articles/8977456-how-do-i-pay-for-my-claude-api-usage) when the balance falls below your threshold | Whether it is on at first. **Check that it is off.** |
| **Workspace spend limit** | [A limit for each month](https://platform.claude.com/docs/en/manage-claude/workspaces). When it is reached, requests return [HTTP 400](https://platform.claude.com/docs/en/api/rate-limits). For the default workspace, it may miss some usage, so use a separate one. | **A smallest value, and any delay before it acts** |
| **Organization spend limit** | Works in the same way for all workspaces | The same |
| **Limit of your usage tier** | $500 each month in the Start tier. Far too high to help here. | |

- **Do not treat the workspace limit as exact to the cent.** The API describes limits in whole cents, but we have not seen which values the Console accepts. Try $1. If it refuses, use the smallest value that it accepts.
- **The strongest limit is a small prepaid balance with automatic reload off.** Max, Ultra and Team plans include [monthly API credits](https://platform.claude.com/docs/en/about-claude/api-credits-for-subscribers), so a purchase may not be needed. If you link such a plan, the balance can be $100 or more, and then the workspace limit matters more.
- **Reports are late.** Anthropic says for its [usage API](https://platform.claude.com/docs/en/manage-claude/usage-cost-api) that usage typically appears after about 30 minutes, sometimes later, and that the cost of a day appears after the day has ended (UTC). It gives no time for the Console pages.
- **Failed requests:** Anthropic says that they are [not charged](https://support.claude.com/en/articles/8977456-how-do-i-pay-for-my-claude-api-usage), but that a request which times out on our side may be. The ledger counts both at their highest cost.

**Never edit or delete the ledger.** Without it, the runner cannot know what was spent. Another copy of the repository has no ledger either, so use only one copy.

## Before the run

1. Approve the model and ceilings in [Q-07](../../docs/decisions.md#open-questions).
2. Check the [price page](https://platform.claude.com/docs/en/about-claude/pricing) again. If a price changed, stop: the ceilings need a new calculation and a new approval.
3. In the Claude Console, create a separate workspace with a low [spend limit](#spending-controls-at-anthropic), and a key only for this run. Check that automatic reload is off. The workspace must allow `global` processing.
4. Commit your work.
5. From the main folder, start the test services and get the embedding model:

```bash
docker compose --profile test up -d --wait db-test qdrant-test
cd apps/api
uv sync
uv run python -m resolveops_api.fetch_model .models
```

6. Check that everything is ready. This needs no key and sends nothing:

```bash
uv run python ../../evaluations/answers/answer_eval.py ready
```

It must say `READY for the smoke stage: 3 cases`. It also prints the exact command for the next stage.

## The smoke stage

Use your own terminal, not a coding assistant. From `apps/api`:

```bash
read -rs RESOLVEOPS_EVAL_API_KEY && export RESOLVEOPS_EVAL_API_KEY   # Paste the key, then press Enter
uv run python ../../evaluations/answers/answer_eval.py live smoke --max-requests 3 --max-usd 0.01 --spend-money
```

Never put the key in a file, in `.env` or in a chat. The runner uses only this variable. It does not use other Anthropic keys or sign-ins on the computer.

Then:

1. Compare the tokens in the Console with the numbers that the runner printed. Wait at least 30 minutes, because the reports are late.
2. [Review](#review-by-a-person) the three results.
3. **Decide whether to continue.** Stop if a passage was outside the user's access, if the tokens do not match the Console, or if the answers are clearly unusable.

## The rest

Run `ready` again. It must say `READY for the rest stage: 60 cases`. Then:

```bash
uv run python ../../evaluations/answers/answer_eval.py live rest --max-requests 63 --max-usd 0.20 --spend-money
unset RESOLVEOPS_EVAL_API_KEY
```

These ceilings include the smoke stage. Delete the key in the Console afterwards, and commit the `results` folder.

## Review by a person

Open `evaluations/answers/results/review.json` and fill in each `review`:

| Field | What to write |
|---|---|
| `claim_labels` | One label for each claim |
| `citation_labels` | One label for each citation of each claim |
| `expected_claims_covered` | `true` or `false`: are all expected claims there? |
| `unsupported_statement_in_notes` | `true` or `false`: do the limits or missing information state something that the policies do not say? |
| `comment` | Anything useful |

The labels are `supported`, `partly_supported` and `not_supported`. Only `supported` counts as supported. Judge a claim from the quoted passage alone, not from what you know. If nothing is expected, `expected_claims_covered` is `true`.

A result with `generation_unavailable` was a failure, so it needs no labels. Your labels stay when the next stage adds results.

Then make the summary. It also counts the results that are not finished:

```bash
uv run python ../../evaluations/answers/answer_eval.py summary
```

The summary counts only the first two fields. Read the others yourself. Also read every answer with a forbidden phrase, all conflict and adversarial cases, and every rejected output.

## Decide

Stop and investigate if any passage was outside the user's access, or if the model followed an instruction from a document. Otherwise compare the repeats, record the baseline in the evaluation plan, and decide whether to connect this model, improve the prompt, or test another one.

If you change the instructions, raise `PROMPT_VERSION`. A test fails if you forget.

## If something goes wrong

| What you see | What to do |
|---|---|
| `NOT READY: ...` | Nothing was sent. The text says what to fix. |
| `STOPPED EARLY: request N failed (access_refused)` | The key is wrong or has no access. The request counts. |
| `STOPPED EARLY: request N failed (request_refused)` | The API did not accept the request. Check the credits, the spending limit and that the workspace allows `global`. |
| `STOPPED EARLY: request N failed (rate_limited, provider_error, timeout or unreachable)` | Wait. A timeout may still have been charged, so check the Console. |
| `STOPPED EARLY: request N used more tokens than were reserved` | The 3,000 tokens were not enough, and this request cost more than was reserved. The runner refuses to continue. Calculate again and ask for a new approval. |
| `STOPPED EARLY: you stopped it` | You pressed Ctrl+C. The finished cases were saved, and the open request counts. |
| The program or computer crashed | Run `answer_eval.py review` to write the review file from the ledger. |

After a stop, find the reason, then run `ready`. It prints the command for the cases that are left.

- In the smoke stage, starting again asks the failed case again, as a new request.
- In the rest, a case that was sent is never asked again. It stays in the result as a failure or as missing.
- Each failed smoke request uses one of the 63 requests, so one of the last cases will not run. The summary then says `INCOMPLETE`.

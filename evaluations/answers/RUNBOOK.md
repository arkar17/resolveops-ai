# Runbook: free answer evaluation

> **Closed by the owner on 2026-12-29 ([D-040](../../docs/decisions.md#d-040-close-the-gemini-evaluation)).** Two attempts failed at Google, the third was not used, and no answer was received. The runner sends nothing more. **Use the [local model](RUNBOOK-local.md) instead.** The text below is a record.

**The spending limit is zero.** No purchase, no billing account, no paid request. If the free tier does not work, the answer is to stop, not to pay. The application then stays in its labelled [demo mode](../../README.md).

The earlier paid plan with Claude Haiku is [cancelled](RUNBOOK-paid-cancelled.md). See [D-036](../../docs/decisions.md#d-036-spend-nothing-and-cancel-the-paid-evaluation).

## The first attempt

On 2026-12-29 at 07:45 UTC, `answer-threshold` failed after 1.9 seconds with `provider_error`: Google answered with an HTTP status of 500 or higher. The runner did not keep the number then. It does now ([D-039](../../docs/decisions.md#d-039-keep-the-safe-details-of-a-failed-request)). This case is not sent again.

**Before the next attempt,** open the [usage page](https://aistudio.google.com/usage) of the project in AI Studio and look for the error of that time. This sends no request:

| Status | What it means | What to do |
|---|---|---|
| 503 | Google was overloaded. This is [not related to your quota](https://discuss.ai.google.dev/t/handling-429-503-errors-from-the-gemini-api/124640). Most likely, but not confirmed. | Try at another time of day. |
| 500 | An internal error at Google. Our request may cause it. | Stop. Look at the request before using another attempt. |
| Other, or nothing shown | Unknown | Send one request only (`--max-requests 2`) and read the details. |

## What it does

It asks `gemini-helium` three fictional questions. **Each question gets one attempt, ever**, so there are at most three attempts in all runs together. A failed or interrupted attempt is used up:

| Case | What it tests |
|---|---|
| `answer-threshold` | The policies have an answer |
| `none-parking` | The policies have no answer |
| `conflict-lamp` | Two policies conflict |

It sends the question, up to 8 fictional policy passages and our instructions. The policies are in a temporary database, so your local application is not used or changed.

**Three cases show whether the connection, the schema and the checks work with a real model. They do not measure quality.**

## Conditions of the free tier

From Google's official pages, read on 2026-12-29:

| | What Google says |
|---|---|
| Model | [`gemini-helium`](https://aistudio.google.com/docs/models/gemini-helium), stable, with structured output. Released on 18 December 2026, with [no shutdown date announced](https://aistudio.google.com/docs/deprecations). |
| Price on the Free tier | Input and output are ["Free of charge"](https://aistudio.google.com/docs/pricing#gemini-helium) |
| Limits | They belong to the project, not to the key. A day ends at midnight Pacific time. [The numbers for this model are not published](https://aistudio.google.com/docs/rate-limits): only your own AI Studio page shows them. Google does not guarantee them. |
| Your data | Google [uses what you send and the replies](https://aistudio.google.com/docs/terms#unpaid-services) to improve its products, and people may read them. **Never send personal, confidential or real company data.** (In the EEA, Switzerland and the UK, the data terms of the paid service apply.) |
| Who may use it | People aged 18 or older, in an [available region](https://aistudio.google.com/docs/available-regions), for professional or business purposes |
| Failed requests | They cost nothing but count against the quota |

### Billing must stay off

**The same request with the same key costs money if its project has billing.** Google decides this by the project. A request cannot ask for "free only", and the reply does not say which tier was used. So the runner cannot check it. **You must.**

If you overlook a billing account, the three requests could cost up to about $0.22. This uses the current prices of $1.50 and $7.50 for a million input and output tokens, and leaves out any tokens that Google adds.

A Google AI Pro or Ultra subscription is [separate from the API](https://aistudio.google.com/docs/google-ai-plans). It is not needed, and it does not make API requests free. Do not claim its monthly API credits for this project: they are for paid keys.

## Set up the account

1. Sign in to [Google AI Studio](https://aistudio.google.com) and accept the terms.
2. On the [Projects](https://aistudio.google.com/projects) page, create a project only for this test. Do not import a project that you use for something else.
3. **Do not select "Set up billing" or "Upgrade", and do not add a card.** Do this also if a page or an error message offers it.
4. If the project shows **Verification needed**, select **Verify project** and scan the code with your phone. [This is free](https://aistudio.google.com/docs/verification). If it does not work, stop here.
5. On the Projects page, look at **Billing Tier**. The project must be on the Free tier, with no billing account.
6. On the [rate limit page](https://aistudio.google.com/rate-limit), choose the project and find Gemini Helium. It must allow at least 3 requests a day and 3 a minute. **If the model is missing or its limit is 0, stop.**
7. Create an [API key](https://aistudio.google.com/api-keys) in this project.

## Check that everything is ready

This needs no key and sends nothing. All your changes must be committed. From the main folder:

```bash
docker compose --profile test up -d --wait --no-build db-test qdrant-test
cd apps/api
uv sync --locked
uv run python -m resolveops_api.fetch_model .models   # Only if .models is empty (128 MB)
uv run python ../../evaluations/answers/free_eval.py ready
```

It must say `READY for the smoke stage: 2 cases`. It cannot check your Google project.

## Run it

**A wrong key also uses up an attempt**, and a failed question cannot be asked again. So check the key, the project and your internet connection first.

Use your own terminal, not a coding assistant. **Look at Billing Tier once more,** then from `apps/api`:

```bash
read -rs RESOLVEOPS_EVAL_GEMINI_FREE_KEY && export RESOLVEOPS_EVAL_GEMINI_FREE_KEY   # Paste the key, then press Enter
uv run python ../../evaluations/answers/free_eval.py live --max-requests 2 --i-checked-billing-is-off
unset RESOLVEOPS_EVAL_GEMINI_FREE_KEY
```

`--max-requests` counts all attempts so far, so 2 sends one request, `none-parking`. If it works, run the same command with 3 for `conflict-lamp`.

Never put the key in a file, in `.env` or in a chat. The runner uses only this variable, and ignores `GEMINI_API_KEY` and `GOOGLE_API_KEY`.

Afterwards:

1. Look at the Projects page again. The project must still be on the Free tier.
2. [Review](#review-by-a-person) the results.
3. Commit the `results` folder at once, also after a failed run: `git add ../../evaluations/answers/results && git commit -m "Record the free smoke evaluation"`. From then on, the runner refuses to start if entries are missing.
4. Delete the key in AI Studio.

## What protects you

- Each request is written to `results/gemini/ledger.jsonl` before it is sent. **Never edit or delete this file.**
- At most 3 attempts are possible in all runs together, one for each case. Failed and interrupted attempts count. No option can raise this.
- The ledger must contain every entry that was ever committed, on any branch. **Before the first commit, nothing notices a deleted `results` folder, and another copy of the repository has its own ledger.** So run it only in this folder, and commit the results at once.
- There is no SDK, and there are no automatic retries, redirects or other models. Any technical failure stops the run.
- If Google asks for payment (HTTP 402) or another model answers, the runner refuses to continue, even after a restart. A project with working billing does **not** cause this. It simply costs money.
- The model, the three requests and the files that judge the answers are fixed in [frozen-gemini.json](frozen-gemini.json).
- Answers pass the same citation, access and policy-change checks as in the application.

## Review by a person

Open `evaluations/answers/results/gemini/review.json` and fill in each `review`:

| Field | What to write |
|---|---|
| `claim_labels` | One label for each claim |
| `citation_labels` | One label for each citation of each claim |
| `expected_claims_covered` | `true` or `false`: are all expected claims there? |
| `unsupported_statement_in_notes` | `true` or `false`: do the limits or missing information state something that the policies do not say? |
| `comment` | Anything useful |

The labels are `supported`, `partly_supported` and `not_supported`. Judge a claim from the quoted passage alone. If nothing is expected, `expected_claims_covered` is `true`. A result with `generation_unavailable` needs no labels.

Then make the summary:

```bash
uv run python ../../evaluations/answers/free_eval.py summary
```

## If something goes wrong

After a stop, find the reason, then run `ready`. It prints the command for the cases that had no attempt yet. The failed case stays failed. **Never solve a problem by turning on billing.**

| What you see | What to do |
|---|---|
| `NOT READY: ...` | Nothing was sent. The text says what to fix. |
| `failed (rate_limited, ...)` | The free quota is used up, or the free tier does not include this model for you. Look at the rate limit page. Wait until after midnight Pacific time before you ask the remaining questions, or stop. |
| `failed (access_refused, ...)` | The key is wrong, or the project must be verified. A new key can need a minute. |
| `failed (request_refused, ...)` | Google did not accept the request. The key can be invalid, the region unavailable or the schema refused. Do not send the remaining questions before you know the reason. |
| `failed (provider_error, http_status=503, ...)` | Google is overloaded. Try at another time of day. |
| `failed (provider_error, http_status=500, ...)` | Stop, and look at the request first. |
| `failed (timeout or unreachable, ...)` | Wait, then decide whether to ask the remaining questions. After a timeout, nobody knows whether Google did the work, so it may have used quota. |
| `failed (schema, ...)` | The reply had an unexpected form. Stop. The adapter needs a correction. Only the adapter and the runner can still change. |
| `shows that the project has billing` | Stop. Check the project's billing in AI Studio and Google Cloud. |
| `was answered by another model` | Stop. Check the official model page. |
| `already had its one attempt` | The evaluation is over. Review what there is. |
| `lacks entries that are in commit` | The ledger was changed or deleted. Restore it from Git. |
| The program or computer crashed | Run `free_eval.py review` to write the review file from the ledger. |

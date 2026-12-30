# Runbook: a model on this Mac

**Status: all 63 questions ran on 2026-12-29. The run is closed, see the [report](REPORT-local-granite-4.2-8b.md). The answer contract has changed since then, so the runner sends nothing more.** It costs nothing: there is no account, key or paid service. Your questions and policies stay on this computer.

The recommended model is **IBM Granite 4.2 8B** (`granite-4.2-8b`). See [D-041](../../docs/decisions.md#d-041-use-granite-42-8b-on-this-mac) for the comparison.

## What it needs

This Mac was checked on 2026-12-29: Apple M5, 16 GB of memory, 47 GB of free disk space.

| | Granite 4.2 8B | Qwen3.5 4B |
|---|---:|---:|
| Download | 5.35 GB | 3.03 GB |
| Weights in memory | 5.0 GiB | 2.8 GiB |
| Memory for 8,192 tokens of context | 1.25 GiB | 0.25 GiB |
| Working memory (rough guess) | 0.4 GiB | 0.4 GiB |
| **Total, estimated** | **about 6.6 GiB** | **about 3.5 GiB** |

Docker's virtual machine used about 1 GiB when we looked, but it may take up to 7.75 GiB. macOS, a browser and the rest need several more. **Granite fits beside the two small test containers, but not beside a full Docker workload.** So before a run:

- Start only `db-test` and `qdrant-test`. Stop other containers that you do not need.
- Close your browser and other large programs.
- Watch **Memory Pressure** in Activity Monitor. If it turns red, stop the model.

These are estimates from the file sizes and the published model configuration. Nothing was measured.

## 1. Install llama.cpp

It is open source (MIT licence) and runs the model on the Mac's graphics processor.

```bash
brew install llama.cpp
llama-server --version
```

## 2. Download the model

From the main folder. This is the only step that needs the internet. If it stops, the same command continues it.

```bash
cd apps/api
uv run python ../../evaluations/answers/local_eval.py fetch --model granite-4.2-8b
```

The file goes to `apps/api/.models/llm`, which Git and Docker ignore. A file with a wrong hash is deleted. The command refuses if less than 10 GB would stay free.

## 3. Start the model

In a second terminal, from `apps/api`, print the command, then run what it prints:

```bash
uv run python ../../evaluations/answers/local_eval.py server --model granite-4.2-8b
```

Leave that terminal open. The server accepts connections only from this computer and cannot download anything.

## 4. Check, then run three cases

```bash
docker compose --profile test up -d --wait --no-build db-test qdrant-test   # From the main folder
cd apps/api
uv run python ../../evaluations/answers/local_eval.py ready --model granite-4.2-8b
uv run python ../../evaluations/answers/local_eval.py live smoke --model granite-4.2-8b
```

`ready` must say `READY for the smoke stage: 3 questions`. It checks the frozen requests, the file and which file the server has open.

## 5. Review, then run the rest

Fill in each `review` in `results/local/granite-4.2-8b/review.json`. The [labels](RUNBOOK.md#review-by-a-person) are `supported`, `partly_supported` and `not_supported`. Then:

```bash
uv run python ../../evaluations/answers/local_eval.py live rest --model granite-4.2-8b
uv run python ../../evaluations/answers/local_eval.py summary --model granite-4.2-8b
```

The rest is 60 questions: every case three times in total, with three different seeds. It refuses to start before you have reviewed the first three.

**Why the screen says "of 69":** 69 is a safety ceiling, not the plan.

| | Requests |
|---|---:|
| The plan: 21 cases, three times | 63 |
| Spare, only for repeating failed smoke cases by hand | 6 |
| **Ceiling** | **69** |

All smoke cases worked the first time, so the spare is no longer usable. A question of the rest is never sent twice, not even after a failure. This evaluation therefore ends at 63 of 69: 3 sent and 60 left.

Afterwards, stop the server with Ctrl+C to free its memory, and commit the `results` folder.

## What protects the results

- Every question is written to `results/local/<model>/ledger.jsonl` before it is asked. This is apart from the closed Gemini ledger. **Never edit or delete either file.**
- A question that was sent is not sent again. Only failed smoke cases can be repeated, by starting the stage again. The failure stays in the ledger.
- You must name the model. There is no default, no retry, and no fallback to another model or service.
- Answers pass the same citation, access and policy-change checks as in the application.

## If something goes wrong

| What you see | What to do |
|---|---|
| `the model server gave no answer` | Start the server, or wait until it has loaded the model. |
| `the server has loaded another file` | Stop it, and start it with the printed command. |
| `failed (request_refused, http_status=400)` on the first question | llama.cpp probably refused our answer schema. Its own terminal says why. The adapter then needs a correction. |
| `failed (timeout, ...)` | The Mac was too slow, probably because memory was full. Close programs. |
| Many rejected answers | This is a result, not a fault. Finish the review before trying the other model. |

To use the smaller model, freeze and commit it first: `local_eval.py freeze --model qwen3.5-4b`. To remove a model, delete its file in `apps/api/.models/llm`.

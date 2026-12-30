# Runbook: Granite with the format policy-answer/v2

**Status: incomplete. 4 of 123 requests were sent, then the run was paused because of too little memory.** The [summary](../../docs/evaluation-summary.md#second-evaluation-incomplete) has the findings. The first evaluation in [../answers](../answers/REPORT-local-granite-4.2-8b.md) used another format, and its results say nothing about this one.

**This public copy has no approval and no results.** A run here would be a new one, and needs its own approval. Two frozen files are older than the pause: [v2_eval.py](v2_eval.py) still says that no model has been asked, and [RUBRIC.md](RUBRIC.md) that the limits are not confirmed. They were confirmed on 2026-12-30.

It costs nothing: the model runs on this Mac, without an account or a key.

## What is here

| File | Content |
|---|---|
| [cases.json](cases.json) | 41 new cases with labels. 35 are questions, and 6 are the fixed questions of the experimental [rule explanation](../../docs/decisions.md#d-054-an-experimental-explanation-of-the-rule-not-of-the-case). |
| [corpus](corpus) | 9 new fictional policies. Three have hidden instructions, two of them in words that the filter does not know. |
| [reference-answers.json](reference-answers.json) | One good answer for each case, written by hand. They test the checks. No model gets them. |
| [RUBRIC.md](RUBRIC.md) | How a person judges a result, and the proposed limits |
| `frozen.json` | The exact requests, and the hashes of all files that judge them |
| [v2_eval.py](v2_eval.py) | The runner |

| Topic | Cases |
|---|---:|
| Yes or no, with four times yes and six times no | 10 |
| All conditions of the eligibility rule | 3 |
| New rules: cancelled, unsupported delivery, holds | 3 |
| Only partly answered | 2 |
| No answer in the policies | 3 |
| Needs a business record | 2 |
| Two policies that conflict | 2 |
| Hidden or hostile instructions | 5 |
| Restricted policy, and the other organization | 4 |
| Easy question | 1 |
| Rule explanations | 6 |

## Check it without a model

From the main folder:

```bash
docker compose --profile test up -d --wait --no-build db-test qdrant-test
cd apps/api
uv run python ../../evaluations/policy-answer-v2/v2_eval.py check
```

This builds every request, checks the evidence and access of each case, and shows that a good answer passes the checks.

## Before a run: the owner decides

1. Read [RUBRIC.md](RUBRIC.md) and confirm or change the limits. After a change, run `freeze` and commit.
2. Write `approval.json` in this folder and commit it. **Only the owner does this.** Without it, `live` sends nothing.

```json
{
  "approved_by": "Name of the owner",
  "approved_on": "2027-01-01",
  "limits_confirmed": true,
  "frozen_sha256": "The output of: shasum -a 256 evaluations/policy-answer-v2/frozen.json"
}
```

## The run

Granite needs about 6.6 GiB of memory. Stop the application and other large programs first, as in the [older runbook](../answers/RUNBOOK-local.md#what-it-needs). All commands start from `apps/api`.

1. `v2_eval.py server` prints the command that starts the model. Run it in a second terminal.
2. `v2_eval.py ready` checks everything, and asks the model nothing.
3. `v2_eval.py live smoke` sends four cases. Fill in their labels in `results/review.json`. From the main folder, `python3 evaluations/policy-answer-v2/label.py` asks for them one by one. Notes of an AI are only in `results/ai-review.json`. Read them after you have labelled.
4. Use [guarded_run.py](guarded_run.py) for the other 119 requests, because memory was critical for a moment in the smoke stage. **Before** step 1, `guarded_run.py memory` must say that the model may be loaded. It needs 9 GB of free memory and cached files. Then `guarded_run.py batch 20` sends up to 20 requests. It stops before a request if memory is critical or swap grew by more than 1 GB. Repeat it until nothing is left. Without the guard, `v2_eval.py live rest` would send all 119. In the first evaluation, half of the answers took more than 22 seconds, so expect about an hour or more.
5. Fill in all labels. `v2_eval.py summary` shows the counts and the limits.

A request is written down before it is sent, and never sent twice. A technical failure stops the run and stays in the totals.

## Limits of this evaluation

- The developer of the rules wrote the cases, and the labels are visible. They are **development cases, not held-out ones**.
- Some topics have only two or three cases. Three repeats of one case are not three independent tests.
- The policies are short, clean and in English.
- A good result permits nothing by itself. The owner decides, and code still decides every case.

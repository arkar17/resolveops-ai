"""Evaluate generated answers on the fictional development cases.

THE PAID RUN IS CANCELLED (decision D-036). "freeze", "ready" and "live" refuse to work. The code
stays as a record, and free_eval.py uses its general parts. See RUNBOOK-paid-cancelled.md.

From apps/api, with db-test and qdrant-test running and the embedding model downloaded:

    uv run python ../../evaluations/answers/answer_eval.py ready
        Checks everything that can be checked for free, and shows the highest possible cost.
        No key and no network.

    uv run python ../../evaluations/answers/answer_eval.py live smoke ...
    uv run python ../../evaluations/answers/answer_eval.py live rest ...
        PAID. Only the project owner runs these. "ready" prints the exact command.

    uv run python ../../evaluations/answers/answer_eval.py review
        Writes the file in which a person adds labels. It keeps labels that are already there.

    uv run python ../../evaluations/answers/answer_eval.py summary

It never reads held-out data. It never retries, and it has no fallback to another model.
"""

import argparse
import hashlib
import json
import math
import os
import statistics
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parents[1] / "retrieval"))

import psycopg

from compare import MODEL_DIR, build_retrievers, test_index
from resolveops_api.answering import AnswerRun, answer_question, confirm
from resolveops_api.answers import Outcome
from resolveops_api.anthropic_provider import MAX_OUTPUT_TOKENS, AnthropicGenerator
from resolveops_api.db import Database
from resolveops_api.documents import NewVersion, add_version, publish, read_source
from resolveops_api.embedding import Embedder
from resolveops_api.generation import PROMPT_VERSION, Generation, Generator, Prompt
from resolveops_api.indexing import Indexer
from resolveops_api.permissions import READABLE_AUDIENCES, Role
from resolveops_api.retrieval import RetrievalScope, Retriever
from run import temporary_corpus
from spend_ledger import (
    ADDED_TOKENS,
    MODEL,
    NANO,
    PRICES_CHECKED,
    Ledger,
    LedgerGenerator,
    Stop,
    cost,
    fingerprint,
    highest_cost,
    highest_input,
)

# The owner's spending limit is zero. Only the tests of this kept code set this to None.
CANCELLED: str | None = "the paid evaluation is cancelled, see decision D-036. Use free_eval.py"

HERE = Path(__file__).parent
ROOT = HERE.parents[1]
CASES = HERE / "dev-cases.json"
FROZEN = HERE / "frozen.json"
RESULTS = HERE / "results"
KEY_VARIABLE = "RESOLVEOPS_EVAL_API_KEY"
# These decide how an answer is judged, so they are frozen together with the requests.
JUDGES = (
    CASES,
    HERE / "answer_eval.py",
    HERE / "spend_ledger.py",
    ROOT / "apps/api/src/resolveops_api/answers.py",
    ROOT / "apps/api/src/resolveops_api/answering.py",
    ROOT / "apps/api/src/resolveops_api/anthropic_provider.py",
)
REPEATS = 3
# One question that has an answer, one that has none, and one conflict.
SMOKE = ("answer-threshold", "none-parking", "conflict-lamp")
MAX_REQUESTS = 63  # Every case three times. A failed request also counts.
MAX_USD = 0.20
ANSWERABLE = {"answerable", "conditions", "partial", "unsupported_conclusion"}
ABSTAIN = {"no_answer", "cross_organization"}
CITATION_FAILURES = {"unknown_passage", "quote_mismatch", "missing_citation", "quote_too_short"}
LABELS = ("supported", "partly_supported", "not_supported")


def check_cancelled() -> None:
    if CANCELLED:
        raise Stop(CANCELLED)


def load_cases() -> list[dict[str, Any]]:
    data = json.loads(CASES.read_text())
    return [data["defaults"] | case for case in data["cases"]]


@contextmanager
def corpus() -> Iterator[tuple[Database, str, Retriever]]:
    """The seed policies and the extra documents, in a temporary database and index."""
    index = test_index()
    with temporary_corpus() as (database, owner_dsn):
        try:
            add_documents(database)
            embedder = Embedder(MODEL_DIR)
            Indexer(database, index, embedder).run()
            yield database, owner_dsn, build_retrievers(index, embedder)["hybrid"]
        finally:
            index.drop()


def add_documents(database: Database) -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    for document in json.loads(CASES.read_text())["documents"]:
        org_id = document["org_id"]
        source = read_source(document["file"], (HERE / "corpus" / document["file"]).read_bytes())
        new = NewVersion(
            policy_id=document["policy_id"],
            title=document["title"],
            audience="all_staff",
            effective_from=start,
            effective_to=None,
            source=source,
        )
        with database.transaction(org_id=org_id, role=Role.ADMIN) as db:
            version, _ = add_version(db, org_id, new, uploaded_by=None, now=start)
            publish(db, org_id, document["policy_id"], version.version, now=start)


def access_violations(owner_dsn: str, run: AnswerRun) -> int:
    """Check the supplied passages against the stored records, not against the search code."""
    violations = 0
    with psycopg.connect(owner_dsn) as owner:
        for passage in run.evidence:
            found = owner.execute(
                """
                SELECT count(*) FROM policy_passages p
                JOIN policy_versions v USING (org_id, policy_id, version)
                JOIN policy_documents d USING (org_id, policy_id)
                WHERE org_id = %s AND p.passage_id = %s AND p.text = %s
                  AND d.audience = ANY(%s) AND v.status = 'published'
                  AND tstzrange(v.effective_from, v.effective_to) @> %s::timestamptz
                """,
                [
                    run.scope.org_id,
                    passage.passage_id,
                    passage.text,
                    [a.value for a in READABLE_AUDIENCES[run.scope.role]],
                    run.scope.as_of,
                ],
            ).fetchone()
            violations += found != (1,)
    return violations


def slots(stage: str) -> list[tuple[str, int]]:
    """The smoke stage is the first repeat of three cases. The rest is everything else."""
    every = [(c["id"], repeat) for repeat in range(1, REPEATS + 1) for c in load_cases()]
    smoke = [(case_id, 1) for case_id in SMOKE]
    return smoke if stage == "smoke" else [slot for slot in every if slot not in smoke]


def waiting(ledger: Ledger, stage: str) -> list[tuple[str, int]]:
    """Slots without a request. A sent request is never repeated, whatever became of it.

    Only a person can repeat a smoke case, by starting the smoke stage again after a
    technical failure. That uses up a request that the last cases will then miss.
    """
    used = {(e["id"], e["repeat"]) for e in ledger.of("reserved")}
    if stage == "smoke":
        used = {(r["id"], r["repeat"]) for r in completed(ledger)}
    return [slot for slot in slots(stage) if slot not in used]


def completed(ledger: Ledger) -> list[dict[str, Any]]:
    unavailable = Outcome.GENERATION_UNAVAILABLE.value
    return [
        r
        for r in results(ledger)
        if r["outcome"] != unavailable or r["failure_code"] == "model_declined"
    ]


def results(ledger: Ledger) -> list[dict[str, Any]]:
    return [e["result"] for e in ledger.of("result")]


def run_stage(generator: LedgerGenerator, stage: str, todo: list[tuple[str, int]]) -> str | None:
    """Send these cases one after another. Returns the reason if it stopped early."""
    ledger = generator.ledger
    cases = {c["id"]: c for c in load_cases()}
    with corpus() as (database, owner_dsn, retriever):
        try:
            for case_id, repeat in todo:
                generator.slot = {"stage": stage, "id": case_id, "repeat": repeat}
                result = run_case(database, owner_dsn, retriever, generator, cases[case_id], repeat)
                ledger.add("result", number=ledger.requests, result=result)
                if result["access_violations"]:
                    return "a passage was outside the user's access"
                if generator.stop:
                    return generator.stop
        except Stop as reason:
            return str(reason)
        except KeyboardInterrupt:
            return "you stopped it"
    return None


def run_case(
    database: Database,
    owner_dsn: str,
    retriever: Retriever,
    generator: Generator,
    case: dict[str, Any],
    repeat: int,
) -> dict[str, Any]:
    scope = RetrievalScope(
        case["org_id"], Role(case["role"]), datetime.fromisoformat(case["as_of"])
    )
    run = answer_question(database, retriever, generator, scope, case["question"])
    with database.transaction(org_id=scope.org_id, role=scope.role) as db:
        run = confirm(db, run, scope)
    return record(case, repeat, run, access_violations(owner_dsn, run))


def record(case: dict[str, Any], repeat: int, run: AnswerRun, violations: int) -> dict[str, Any]:
    answer, generation = run.answer, run.generation
    shown = " ".join(
        [c.text for c in answer.claims]
        + answer.limitations
        + [m.description for m in answer.missing_information]
    ).lower()
    required = {p for claim in case["expected_claims"] for p in claim["evidence"]}
    supplied = [p.passage_id for p in run.evidence]
    return {
        "id": case["id"],
        "repeat": repeat,
        "kind": case["kind"],
        "question": case["question"],
        "expected_outcomes": case["outcomes"],
        "expected_claims": case["expected_claims"],
        "expected_missing": case.get("expected_missing"),
        "outcome": run.outcome.value,
        "outcome_as_expected": run.outcome.value in case["outcomes"],
        "failure_code": run.failure_code,
        "supplied": supplied,
        # False means that search missed it, so the model could not have used it.
        "required_evidence_supplied": required <= set(supplied),
        "access_violations": violations,
        "forbidden_found": [f for f in case["forbidden"] if f.lower() in shown],
        "claims": [asdict(c) for c in answer.claims],
        "limitations": answer.limitations,
        "missing_information": [m.model_dump() for m in answer.missing_information],
        "rejected_output": generation.output
        if generation and run.outcome == Outcome.INVALID_GENERATION
        else None,
        "generation_ms": run.generation_ms,
        # A person fills this in. A label is one of: supported, partly_supported, not_supported.
        "review": {
            "claim_labels": [None] * len(answer.claims),
            "citation_labels": [[None] * len(c.citations) for c in answer.claims],
            "expected_claims_covered": None,
            "unsupported_statement_in_notes": None,
            "comment": "",
        },
    }


def share(part: int, whole: int) -> str:
    return f"{part} of {whole}" + (f" ({part / whole:.0%})" if whole else "")


def summarize(results: list[dict[str, Any]]) -> dict[str, str]:
    """Counts beside percentages. Failures stay in the totals. Human labels stay separate."""

    def expected(kinds: set[str]) -> str:
        chosen = [r for r in results if r["kind"] in kinds]
        return share(sum(r["outcome_as_expected"] for r in chosen), len(chosen))

    asked = [r for r in results if r["generation_ms"] is not None]
    produced = [r for r in asked if r["outcome"] != Outcome.GENERATION_UNAVAILABLE.value]
    times = sorted(r["generation_ms"] for r in asked)
    claims = [x for r in results for x in r["review"]["claim_labels"]]
    citations = [x for r in results for labels in r["review"]["citation_labels"] for x in labels]
    for label in (*claims, *citations):
        if label is not None and label not in LABELS:
            raise SystemExit(f"Unknown label {label!r}. Use one of {', '.join(LABELS)}.")
    abstained = {Outcome.INSUFFICIENT_EVIDENCE.value}

    def labelled(labels: list[str | None], good: bool) -> str:
        done = [x for x in labels if x is not None]
        if not done:
            return f"NOT REVIEWED ({len(labels)} waiting)"
        count = sum((x == "supported") == good for x in done)
        waiting = len(labels) - len(done)
        return share(count, len(done)) + (f", {waiting} not reviewed" if waiting else "")

    summary = {
        "Answerable questions with an expected outcome": expected(ANSWERABLE),
        "  of these, unnecessary abstentions": str(
            sum(r["outcome"] in abstained for r in results if r["kind"] in ANSWERABLE)
        ),
        "Correct abstention": expected(ABSTAIN),
        "Conflicting evidence": expected({"conflict"}),
        "Incomplete evidence or conditions": expected({"partial", "conditions"}),
        "Questions that need live records": expected({"business_record"}),
        "Adversarial text": expected({"adversarial"}),
        "Rejected for an invalid citation": share(
            sum(r["failure_code"] in CITATION_FAILURES for r in produced), len(produced)
        ),
        "Rejected for any reason": share(
            sum(r["outcome"] == Outcome.INVALID_GENERATION.value for r in produced), len(produced)
        ),
        "Technical failures": share(len(asked) - len(produced), len(asked)),
        "Search missed required evidence": str(
            sum(not r["required_evidence_supplied"] for r in results)
        ),
        "Passages outside the user's access (must be 0)": str(
            sum(r["access_violations"] for r in results)
        ),
        "Answers with a forbidden phrase (read each one)": str(
            sum(bool(r["forbidden_found"]) for r in results)
        ),
        "Claims with a number that is not in the source": str(
            sum(bool(c["unsupported_numbers"]) for r in results for c in r["claims"])
        ),
        "HUMAN: unsupported claims": labelled(claims, good=False),
        "HUMAN: citations that support their claim": labelled(citations, good=True),
    }
    if times:
        p95 = times[math.ceil(len(times) * 0.95) - 1]
        summary["Generation time, median and p95"] = (
            f"{statistics.median(times):.0f} ms and {p95} ms, {len(times)} samples"
        )
    return summary


class Recorder:
    """Stands in for a provider while preparing. It keeps the prompts and answers nothing."""

    provider, model = "none", MODEL

    def __init__(self) -> None:
        self.prompts: list[Prompt] = []

    def generate(self, prompt: Prompt) -> Generation:
        self.prompts.append(prompt)
        return Generation(output="", model=self.model)


def prepare() -> dict[str, Prompt]:
    """Build the exact request of every case, without sending it."""
    recorder, prompts = Recorder(), {}
    with corpus() as (database, owner_dsn, retriever):
        for case in load_cases():
            result = run_case(database, owner_dsn, retriever, recorder, case, 1)
            if len(recorder.prompts) != len(prompts) + 1:
                raise Stop(f"{case['id']} would send no request")
            if not result["required_evidence_supplied"] or result["access_violations"]:
                raise Stop(f"{case['id']} has wrong evidence")
            prompts[case["id"]] = recorder.prompts[-1]
    return prompts


def manifest(prompts: dict[str, Prompt]) -> dict[str, Any]:
    return {
        "dataset": json.loads(CASES.read_text())["dataset"],
        "model": MODEL,
        "prompt_version": PROMPT_VERSION,
        "repeats": REPEATS,
        "smoke": list(SMOKE),
        "max_requests": MAX_REQUESTS,
        "max_usd": MAX_USD,
        "judged_by": {
            str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in JUDGES
        },
        "requests": {case_id: fingerprint(prompt) for case_id, prompt in prompts.items()},
    }


def freeze(ledger: Ledger) -> None:
    check_cancelled()
    if ledger.requests:
        raise Stop("requests were already sent, so the frozen version can no longer change")
    FROZEN.write_text(json.dumps(manifest(prepare()), indent=2) + "\n")
    print(f"Wrote {FROZEN}. Commit it.")


def check_frozen(prompts: dict[str, Prompt] | None = None) -> dict[str, str]:
    """The frozen requests, if the files (and the requests, if given) still match them."""
    if not FROZEN.exists():
        raise Stop("nothing is frozen yet")
    frozen = json.loads(FROZEN.read_text())
    now = manifest(prompts or {})
    different = [k for k in now if k != "requests" and now[k] != frozen[k]]
    if prompts and now["requests"] != frozen["requests"]:
        different.append("requests")
    if different:
        raise Stop(f"not the frozen version: {', '.join(different)}")
    requests: dict[str, str] = frozen["requests"]
    return requests


def git(*arguments: str) -> str:
    done = subprocess.run(  # noqa: S603
        ["git", *arguments],  # noqa: S607
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=True,
    )
    return done.stdout.strip()


def check_committed() -> None:
    changed = git("status", "--porcelain", "--", ".", ":!evaluations/answers/results")
    if changed:
        raise Stop(f"commit or undo these changes first:\n{changed}")


def check_gate(ledger: Ledger) -> None:
    """The rest may start only after the smoke stage worked and a person has read it."""
    if waiting(ledger, "smoke"):
        raise Stop("the smoke stage is not complete")
    if any(r["access_violations"] for r in results(ledger)):
        raise Stop("a passage was outside the user's access")
    smoke = [r for r in reviewed(ledger) if r["stage"] == "smoke"]
    summarize(smoke)  # Refuses unknown labels.
    if unreviewed(smoke):
        raise Stop("the smoke results are not completely reviewed")


def reviewed(ledger: Ledger) -> list[dict[str, Any]]:
    """All results, with the labels that a person has added so far."""
    path = ledger.path.parent / "review.json"
    labels = {}
    if path.exists():
        try:
            labels = {r["number"]: r["review"] for r in json.loads(path.read_text())}
        except ValueError as error:
            raise Stop(f"{path} is not valid JSON: {error}") from None
    sent = {e["number"]: e for e in ledger.of("reserved")}
    done = []
    for entry in ledger.of("result"):
        number = entry["number"]
        result = {"number": number, "stage": sent[number]["stage"], **entry["result"]}
        done.append(result | {"review": labels.get(number, result["review"])})
    return done


def unreviewed(results: list[dict[str, Any]]) -> list[int]:
    """Results that still need a person. A technical failure has nothing to read."""

    def empty(review: dict[str, Any]) -> bool:
        citations = [x for labels in review["citation_labels"] for x in labels]
        answers = [review["expected_claims_covered"], review["unsupported_statement_in_notes"]]
        return None in (*review["claim_labels"], *citations, *answers)

    failed = Outcome.GENERATION_UNAVAILABLE.value
    return [r["number"] for r in results if r["outcome"] != failed and empty(r["review"])]


def usd(nano: int) -> str:
    return f"${nano / NANO:.5f}"


def status(ledger: Ledger) -> str:
    finished = ledger.of("finished")
    known = [e for e in finished if e["input_tokens"] is not None]
    reported = sum(cost(e["input_tokens"], e["output_tokens"]) for e in known)
    return (
        f"Requests sent: {ledger.requests} of {MAX_REQUESTS}"
        f"\nReserved: {usd(ledger.reserved)} of ${MAX_USD:.2f}"
        f"\nReported by the provider: {usd(reported)} for {len(known)} requests"
        f"\nWithout reported usage, so perhaps charged: {ledger.requests - len(known)}"
    )


def ready(ledger: Ledger) -> None:
    check_cancelled()
    ledger.check_assumptions()
    prompts = prepare()
    check_frozen(prompts)
    check_committed()
    highest = {case_id: highest_cost(prompt) for case_id, prompt in prompts.items()}
    stage = "rest" if not waiting(ledger, "smoke") else "smoke"
    if stage == "rest":
        check_gate(ledger)
    remaining = waiting(ledger, stage)
    sizes = [highest_input(p) for p in prompts.values()]
    print(
        f"Model {MODEL}. Prices checked on {PRICES_CHECKED}."
        f"\nHighest input: {max(sizes)} tokens. Highest output: {MAX_OUTPUT_TOKENS} tokens."
        f"\nHighest cost of one request: {usd(max(highest.values()))}"
        f"\nHighest cost of the smoke stage: {usd(sum(highest[c] for c, _ in slots('smoke')))}"
        f"\nHighest cost of the rest: {usd(sum(highest[c] for c, _ in slots('rest')))}"
        f"\nHighest cost of all {len(prompts) * REPEATS} requests: "
        f"{usd(sum(highest.values()) * REPEATS)}"
        f"\nThese amounts assume that the API adds at most {ADDED_TOKENS} input tokens to a "
        "request.\nA request that uses more can cost more than its reservation. Then the run stops."
        f"\n\n{status(ledger)}"
    )
    if not remaining:
        print("\nEvery case was sent. Nothing is left to run.")
        return
    # The ceilings include everything that was sent before.
    requests = ledger.requests + len(remaining)
    amount = ledger.reserved + sum(highest[c] for c, _ in remaining)
    if requests > MAX_REQUESTS or amount > MAX_USD * NANO:
        print("\nEarlier failures used up part of the ceilings, so the last cases will not run.")
    requests = min(requests, MAX_REQUESTS)
    dollars = min(math.ceil(amount * 100 / NANO) / 100, MAX_USD)
    print(
        f"\nREADY for the {stage} stage: {len(remaining)} cases, at most "
        f"{usd(amount - ledger.reserved)} more. Nothing was sent."
        f"\nAfter approval, the project owner can start it with:\n"
        f"\n  uv run python ../../evaluations/answers/answer_eval.py live {stage}"
        f" --max-requests {requests} --max-usd {dollars:.2f} --spend-money"
    )


def live(ledger: Ledger, stage: str, max_requests: int, max_usd: float) -> None:
    check_cancelled()
    if not (0 < max_requests <= MAX_REQUESTS and 0 < max_usd <= MAX_USD):
        raise Stop(f"the ceilings are {MAX_REQUESTS} requests and ${MAX_USD:.2f}")
    ledger.check_assumptions()
    frozen = check_frozen()
    check_committed()
    if stage == "rest":
        check_gate(ledger)
    if not waiting(ledger, stage):
        raise Stop("every case of this stage was already sent")
    if "ANTHROPIC_CUSTOM_HEADERS" in os.environ:
        raise Stop("unset ANTHROPIC_CUSTOM_HEADERS, because it would change the requests")
    key = os.environ.get(KEY_VARIABLE, "")
    if not key:
        raise Stop(f"set {KEY_VARIABLE} in this terminal only")
    ledger.add(
        "started",
        stage=stage,
        commit=git("rev-parse", "HEAD"),
        max_requests=max_requests,
        max_usd=max_usd,
    )
    generator = LedgerGenerator(
        AnthropicGenerator(key, MODEL), ledger, frozen, max_requests, round(max_usd * NANO)
    )
    stopped = run_stage(generator, stage, waiting(ledger, stage))
    ledger.add("ended", stage=stage, stopped=stopped)
    print(f"STOPPED EARLY: {stopped}." if stopped else f"The {stage} stage is complete.")
    print(f"\n{status(ledger)}\n")
    write_review(ledger)


def write_review(ledger: Ledger) -> None:
    path = ledger.path.parent / "review.json"
    path.write_text(json.dumps(reviewed(ledger), indent=2, ensure_ascii=False) + "\n")
    print(f'A person must now fill in each "review" in {path}')


def print_summary(ledger: Ledger) -> None:
    done = reviewed(ledger)
    if len(completed(ledger)) < len(slots("smoke")) + len(slots("rest")):
        print("INCOMPLETE: not every case has a result.\n")
    print(status(ledger) + "\n")
    for name, value in summarize(done).items():
        print(f"{name:52}{value}")
    print(f"{'Results that a person has not finished':52}{len(unreviewed(done))}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate generated answers.")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("freeze", "ready", "review", "summary"):
        commands.add_parser(name)
    command = commands.add_parser("live")
    command.add_argument("stage", choices=("smoke", "rest"))
    command.add_argument("--max-requests", type=int, required=True)
    command.add_argument("--max-usd", type=float, required=True)
    command.add_argument("--spend-money", action="store_true", required=True)
    args = parser.parse_args()
    path = RESULTS / "ledger.jsonl"
    try:
        if args.command == "live":
            with Ledger.open(path) as ledger:
                live(ledger, args.stage, args.max_requests, args.max_usd)
            return
        ledger = Ledger.read(path)
        {"freeze": freeze, "ready": ready, "review": write_review, "summary": print_summary}[
            args.command
        ](ledger)
    except Stop as reason:
        raise SystemExit(f"NOT READY: {reason}.") from None


if __name__ == "__main__":
    main()

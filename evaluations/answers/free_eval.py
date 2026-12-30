"""The three smoke cases with a free model. See RUNBOOK.md and decisions D-036 to D-040.

CLOSED by the owner on 2026-12-29, after two failed attempts and no answer. Nothing more is sent.
The ledger keeps every attempt. "review" and "summary" still work.

From apps/api, with db-test and qdrant-test running and the embedding model downloaded:

    uv run python ../../evaluations/answers/free_eval.py ready
        Checks everything that can be checked here. No key, and nothing is sent.

    uv run python ../../evaluations/answers/free_eval.py live ...
        Only the project owner runs this. "ready" prints the exact command.

    uv run python ../../evaluations/answers/free_eval.py review
    uv run python ../../evaluations/answers/free_eval.py summary

The spending limit is zero. This program cannot see whether a Google project has billing, so the
owner must check that. Each case gets one attempt, ever: a failed or interrupted case is not sent
again, not even after a restart. There are no retries and no fallback to another model.
"""

import argparse
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

from answer_eval import (
    CASES,
    HERE,
    ROOT,
    SMOKE,
    check_committed,
    completed,
    git,
    prepare,
    reviewed,
    run_stage,
    summarize,
    unreviewed,
    write_review,
)
from resolveops_api.answers import InvalidGeneration, Usage
from resolveops_api.gemini_provider import (
    DEFAULT_MODEL,
    MAX_OUTPUT_TOKENS,
    GeminiGenerator,
    wire,
)
from resolveops_api.generation import PROMPT_VERSION, Generation, GenerationUnavailable, Prompt
from spend_ledger import Ledger, LedgerGenerator, Stop

MODEL = DEFAULT_MODEL
TERMS_CHECKED = "2026-12-29"
# Not the usual GEMINI_API_KEY, so that a key for another project is never used by accident.
KEY_VARIABLE = "RESOLVEOPS_EVAL_GEMINI_FREE_KEY"
FROZEN = HERE / "frozen-gemini.json"
RESULTS = HERE / "results" / "gemini"
# For all runs together. Each case has one attempt, and a failed attempt counts.
MAX_REQUESTS = 3
# The model's name, perhaps with a version or date. Not a sibling such as "gemini-helium-lite".
SAME_MODEL = re.compile(re.escape(MODEL) + r"(-\d+)*")
# After the first request, only these may still change. They send and report, but do not judge.
REPAIRABLE = {
    "evaluations/answers/free_eval.py",
    "apps/api/src/resolveops_api/gemini_provider.py",
}
JUDGES = (
    CASES,
    HERE / "answer_eval.py",
    HERE / "free_eval.py",
    HERE / "spend_ledger.py",
    ROOT / "apps/api/src/resolveops_api/answers.py",
    ROOT / "apps/api/src/resolveops_api/answering.py",
    ROOT / "apps/api/src/resolveops_api/gemini_provider.py",
)


def fingerprint(prompt: Prompt) -> str:
    return hashlib.sha256(wire(prompt, MODEL)).hexdigest()


class FreeGenerator(LedgerGenerator):
    """Passes a prompt on only if it is frozen, and only after writing it to the ledger."""

    provider = "gemini"
    model = MODEL

    def __init__(
        self,
        inner: GeminiGenerator,
        ledger: Ledger,
        frozen: dict[str, str],
        max_requests: int,
    ) -> None:
        ceiling = min(max_requests, MAX_REQUESTS)
        super().__init__(inner, ledger, frozen, ceiling, max_nano_usd=0)
        self.adapter = inner

    def generate(self, prompt: Prompt) -> Generation:
        if self.stop:
            raise Stop(self.stop)
        check_open(self.ledger)
        if self.slot["id"] not in unsent(self.ledger):
            raise Stop(f"{self.slot['id']} already had its one attempt")
        if fingerprint(prompt) != self.frozen[self.slot["id"]]:
            raise Stop("this request differs from the frozen one")
        if self.ledger.requests + 1 > self.max_requests:
            raise Stop("the request ceiling was reached")
        number = self.ledger.requests + 1
        self.ledger.add("reserved", number=number, nano_usd=0, **self.slot)
        try:
            generation = self.inner.generate(prompt)
        except (GenerationUnavailable, InvalidGeneration) as error:
            self._finished(number, prompt, error.usage, error.code)
            raise
        usage = None
        if generation.input_tokens is not None and generation.output_tokens is not None:
            usage = Usage(generation.model, generation.input_tokens, generation.output_tokens)
        self._finished(number, prompt, usage, None)
        return generation

    def _finished(self, number: int, prompt: Prompt, usage: Usage | None, code: str | None) -> None:
        details = self.adapter.failure
        self.ledger.add(
            "finished",
            number=number,
            code=code,
            details=details,
            model=usage.model if usage else None,
            input_tokens=usage.input_tokens if usage else None,
            output_tokens=usage.output_tokens if usage else None,
        )
        broken = None
        if code == "billing_required":
            broken = f"request {number} shows that the project has billing"
        elif usage is None:
            why = [code or "no usage reported", *(f"{k}={v}" for k, v in details.items())]
            self.stop = f"request {number} failed ({', '.join(why)})"
        elif not SAME_MODEL.fullmatch(usage.model):
            broken = f"request {number} was answered by another model"
        if broken:
            self.stop = broken
            self.ledger.add("assumption_broken", number=number, reason=broken)


def check_open(ledger: Ledger) -> None:
    if ledger.of("closed"):
        raise Stop("the owner closed this evaluation, see decision D-040. Use local_eval.py")
    for entry in ledger.of("assumption_broken"):
        raise Stop(f"{entry['reason']}. The owner must decide before anything else is sent")


def unsent(ledger: Ledger) -> list[str]:
    """The cases without an attempt. What became of an attempt makes no difference."""
    used = {e["id"] for e in ledger.of("reserved")}
    return [case_id for case_id in SMOKE if case_id not in used]


def check_history(ledger: Ledger) -> None:
    """The ledger on disk must continue every version of it that was ever committed."""
    name = str((RESULTS / "ledger.jsonl").relative_to(ROOT))
    here = ledger.path.read_text().splitlines() if ledger.path.exists() else []
    for commit in git("log", "--all", "--diff-filter=AM", "--format=%H", "--", name).split():
        committed = git("show", f"{commit}:{name}").splitlines()
        if here[: len(committed)] != committed:
            raise Stop(f"{name} lacks entries that are in commit {commit[:7]}. Restore it from Git")


def manifest(prompts: dict[str, Prompt]) -> dict[str, Any]:
    return {
        "dataset": json.loads(CASES.read_text())["dataset"],
        "model": MODEL,
        "prompt_version": PROMPT_VERSION,
        "smoke": list(SMOKE),
        "max_requests": MAX_REQUESTS,
        "max_usd": 0,
        "judged_by": {
            str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in JUDGES
        },
        "requests": {case_id: fingerprint(prompt) for case_id, prompt in prompts.items()},
    }


def smoke_prompts() -> dict[str, Prompt]:
    prompts = prepare()  # Checks the evidence and access of every case. Sends nothing.
    return {case_id: prompts[case_id] for case_id in SMOKE}


def close(ledger: Ledger) -> None:
    """Add the final state of every case. The earlier entries stay as they are."""
    check_history(ledger)
    check_open(ledger)
    cases = dict.fromkeys(unsent(ledger), "not attempted")
    answered = {r["id"] for r in completed(ledger)}
    finished = {e["number"]: e for e in ledger.of("finished")}
    for sent in ledger.of("reserved"):
        end = finished.get(sent["number"], {})
        details = end.get("details", {})
        shown = ", ".join(f"{k}={v}" for k, v in details.items()) or "exact HTTP status unknown"
        failed = f"failed: {end.get('code', 'interrupted')}, {shown}"
        cases[sent["id"]] = "has a result" if sent["id"] in answered else failed
    ledger.add(
        "closed",
        by="owner",
        cases={case_id: cases[case_id] for case_id in SMOKE},
        answer_quality="reviewed separately" if answered else "unverified: no answer was received",
    )
    print(json.dumps(ledger.of("closed")[-1], indent=2))


def freeze(ledger: Ledger) -> None:
    check_history(ledger)
    check_open(ledger)
    now = manifest(smoke_prompts())
    if ledger.requests:
        check_repair(json.loads(FROZEN.read_text()), now)
    FROZEN.write_text(json.dumps(now, indent=2) + "\n")
    print(f"Wrote {FROZEN}. Commit it.")


def check_repair(before: dict[str, Any], now: dict[str, Any]) -> None:
    """After the first request, the questions, the requests and the judging must stay the same."""

    def fixed(version: dict[str, Any]) -> dict[str, Any]:
        files = {k: v for k, v in version["judged_by"].items() if k not in REPAIRABLE}
        return version | {"judged_by": files}

    old, new = fixed(before), fixed(now)
    different = [k for k in sorted(old.keys() | new.keys()) if old.get(k) != new.get(k)]
    if different:
        raise Stop(f"requests were already sent, so these can no longer change: {different}")


def check_frozen(prompts: dict[str, Prompt] | None = None) -> dict[str, str]:
    """The frozen requests, if the files (and the requests, if given) still match them."""
    if not FROZEN.exists():
        raise Stop("nothing is frozen yet")
    frozen = json.loads(FROZEN.read_text())
    now = manifest(prompts or {})
    different = [k for k in now if k != "requests" and now[k] != frozen.get(k)]
    if prompts and now["requests"] != frozen["requests"]:
        different.append("requests")
    if different:
        raise Stop(f"not the frozen version: {', '.join(different)}")
    requests: dict[str, str] = frozen["requests"]
    if set(requests) != set(SMOKE) or len(set(requests.values())) != MAX_REQUESTS:
        raise Stop("not exactly three different requests are frozen")
    return requests


def status(ledger: Ledger) -> str:
    known = [e for e in ledger.of("finished") if e["input_tokens"] is not None]
    closed = [f"\n  {k}: {v}" for e in ledger.of("closed") for k, v in e["cases"].items()]
    done = {r["id"] for r in completed(ledger)}
    lost = [e["id"] for e in ledger.of("reserved") if e["id"] not in done]
    failed = [
        f"\n  request {e['number']}: {e['code']}, "
        + (", ".join(f"{k}={v}" for k, v in e.get("details", {}).items()) or "no details recorded")
        for e in ledger.of("finished")
        if e["code"]
    ]
    return (
        f"Attempts used: {ledger.requests} of {MAX_REQUESTS}, for all runs together"
        f"\nCases that failed and are not sent again: {', '.join(lost) or 'none'}"
        f"{''.join(failed)}"
        f"\nTokens reported: {sum(e['input_tokens'] for e in known)} in, "
        f"{sum(e['output_tokens'] for e in known)} out, for {len(known)} requests"
        f"\nWithout reported usage, so the outcome at Google is unknown: "
        f"{ledger.requests - len(known)}"
        f"{'\nCLOSED by the owner. Final state:' if closed else ''}{''.join(closed)}"
    )


def ready(ledger: Ledger) -> None:
    check_history(ledger)
    check_open(ledger)
    prompts = smoke_prompts()
    check_frozen(prompts)
    check_committed()
    remaining = unsent(ledger)
    print(
        f"Model {MODEL}. Prices and terms checked on {TERMS_CHECKED}."
        f"\nLargest request: {max(len(wire(p, MODEL)) for p in prompts.values())} bytes. "
        f"Highest output: {MAX_OUTPUT_TOKENS} tokens."
        f"\n\n{status(ledger)}"
    )
    if not remaining:
        print("\nEvery case had its one attempt. Nothing is left to run.")
        return
    print(
        f"\nREADY for the smoke stage: {len(remaining)} cases. This check sent nothing."
        "\nNOT CHECKED, because this program cannot see it: that the Google project is on the "
        "Free tier with no billing account. Check it in AI Studio immediately before the run."
        f"\nThen the project owner can send ONE request, for {remaining[0]}, with:\n"
        "\n  uv run python ../../evaluations/answers/free_eval.py live"
        f" --max-requests {ledger.requests + 1} --i-checked-billing-is-off"
    )


def live(ledger: Ledger, max_requests: int) -> None:
    if not 0 < max_requests <= MAX_REQUESTS:
        raise Stop(f"the ceiling is {MAX_REQUESTS} requests for all runs together")
    check_history(ledger)
    check_open(ledger)
    frozen = check_frozen()
    check_committed()
    remaining = unsent(ledger)
    if not remaining:
        raise Stop("every case already had its one attempt")
    key = os.environ.get(KEY_VARIABLE, "")
    if not key:
        raise Stop(f"set {KEY_VARIABLE} in this terminal only")
    if not key.isascii() or not key.isprintable() or " " in key:
        raise Stop("the key has a space or an unusual character, so it was not pasted correctly")
    ledger.add(
        "started",
        stage="smoke",
        commit=git("rev-parse", "HEAD"),
        max_requests=max_requests,
        max_usd=0,
        owner_checked_billing_is_off=True,
    )
    generator = FreeGenerator(GeminiGenerator(key, MODEL), ledger, frozen, max_requests)
    stopped = run_stage(generator, "smoke", [(case_id, 1) for case_id in remaining])
    ledger.add("ended", stage="smoke", stopped=stopped)
    print(f"STOPPED EARLY: {stopped}." if stopped else "Every case had its attempt.")
    print(f"\n{status(ledger)}\n")
    write_review(ledger)


def print_summary(ledger: Ledger) -> None:
    done = reviewed(ledger)
    if len(completed(ledger)) < len(SMOKE):
        print("INCOMPLETE: not every case has a result.\n")
    print("Three cases show whether this works at all. They do not measure quality.\n")
    print(status(ledger) + "\n")
    for name, value in summarize(done).items():
        print(f"{name:52}{value}")
    print(f"{'Results that a person has not finished':52}{len(unreviewed(done))}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate a free model on three cases.")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("freeze", "ready", "review", "summary", "close"):
        commands.add_parser(name)
    command = commands.add_parser("live")
    command.add_argument("--max-requests", type=int, required=True)
    command.add_argument("--i-checked-billing-is-off", action="store_true", required=True)
    args = parser.parse_args()
    path: Path = RESULTS / "ledger.jsonl"
    try:
        # The entry that closes this evaluation is in the ledger, which is not public.
        if not path.exists():
            raise Stop(
                "the owner closed this evaluation, see decision D-040. Its ledger is private"
            )
        if args.command in ("live", "close"):
            RESULTS.parent.mkdir(exist_ok=True)
            with Ledger.open(path) as ledger:
                live(ledger, args.max_requests) if args.command == "live" else close(ledger)
            return
        ledger = Ledger.read(path)
        {"freeze": freeze, "ready": ready, "review": write_review, "summary": print_summary}[
            args.command
        ](ledger)
    except Stop as reason:
        raise SystemExit(f"NOT READY: {reason}.") from None


if __name__ == "__main__":
    main()

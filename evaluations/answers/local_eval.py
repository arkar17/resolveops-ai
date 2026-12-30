"""The development cases with a model on this computer. See RUNBOOK-local.md and decision D-041.

From apps/api, with db-test and qdrant-test running and the embedding model downloaded:

    uv run python ../../evaluations/answers/local_eval.py COMMAND --model granite-4.2-8b

    fetch         Download the model file once (several GB), and check its hash.
    server        Print the command that starts the model. It starts nothing.
    freeze        Record the exact requests. Not possible after the first request.
    ready         Check everything. It asks the model nothing.
    live smoke    Three cases. Then a person must review them.
    live rest     Everything else: 21 cases, three times each.
    review        Write the file in which a person adds labels.
    summary

The model must always be named. Each model has its own ledger, apart from the closed Gemini one.
Nothing is sent to another computer, except that "fetch" downloads from Hugging Face.
"""

import argparse
import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from answer_eval import (
    CASES,
    HERE,
    REPEATS,
    ROOT,
    SMOKE,
    check_committed,
    check_gate,
    completed,
    git,
    prepare,
    reviewed,
    run_stage,
    slots,
    summarize,
    unreviewed,
    waiting,
    write_review,
)
from compare import MODEL_DIR
from resolveops_api.answers import InvalidGeneration, Usage
from resolveops_api.fetch_model import matches
from resolveops_api.generation import PROMPT_VERSION, Generation, GenerationUnavailable, Prompt
from resolveops_api.local_provider import (
    CONTEXT_TOKENS,
    DEFAULT_PORT,
    HOST,
    MODELS,
    LocalGenerator,
    LocalModel,
    ServerInfo,
    wire,
)
from spend_ledger import Ledger, LedgerGenerator, Stop

RESULTS = HERE / "results" / "local"
FILES = MODEL_DIR.resolve() / "llm"
# Every case three times, and room for a person to repeat failed smoke cases.
MAX_REQUESTS = 69
SPARE_DISK_BYTES = 10_000_000_000
JUDGES = (
    CASES,
    HERE / "answer_eval.py",
    HERE / "local_eval.py",
    HERE / "spend_ledger.py",
    ROOT / "apps/api/src/resolveops_api/answers.py",
    ROOT / "apps/api/src/resolveops_api/answer_rules.py",
    ROOT / "apps/api/src/resolveops_api/answering.py",
    ROOT / "apps/api/src/resolveops_api/local_models.json",
    ROOT / "apps/api/src/resolveops_api/local_provider.py",
)


def ledger_path(model: LocalModel) -> Path:
    return RESULTS / model.name / "ledger.jsonl"


def frozen_path(model: LocalModel) -> Path:
    return HERE / f"frozen-local-{model.name}.json"


def fingerprint(prompt: Prompt, model: LocalModel) -> str:
    return hashlib.sha256(wire(prompt, model.name)).hexdigest()


class RecordedGenerator(LedgerGenerator):
    """Passes a prompt on only if it is frozen, and only after writing it to the ledger."""

    provider = "local"

    def __init__(self, inner: LocalGenerator, ledger: Ledger, frozen: dict[str, str]) -> None:
        super().__init__(inner, ledger, frozen, MAX_REQUESTS, max_nano_usd=0)
        self.adapter = inner
        self.model = inner.model

    def generate(self, prompt: Prompt) -> Generation:
        if self.stop:
            raise Stop(self.stop)
        slot = (self.slot["id"], self.slot["repeat"])
        if slot not in waiting(self.ledger, self.slot["stage"]):
            raise Stop(f"{slot[0]} was already sent for repeat {slot[1]}")
        if fingerprint(prompt, MODELS[self.model]) != self.frozen[slot[0]]:
            raise Stop("this request differs from the frozen one")
        if self.ledger.requests + 1 > self.max_requests:
            raise Stop("the request ceiling was reached")
        number = self.ledger.requests + 1
        # The same seed would give three equal answers instead of showing the variation.
        self.adapter.seed = slot[1]
        self.ledger.add("reserved", number=number, nano_usd=0, seed=slot[1], **self.slot)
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
        if usage is None:
            why = [code or "no usage reported", *(f"{k}={v}" for k, v in details.items())]
            self.stop = f"request {number} failed ({', '.join(why)})"


def manifest(model: LocalModel, prompts: dict[str, Prompt]) -> dict[str, Any]:
    return {
        "dataset": json.loads(CASES.read_text())["dataset"],
        "model": model.name,
        "file_sha256": model.sha256,
        "prompt_version": PROMPT_VERSION,
        "repeats": REPEATS,
        "smoke": list(SMOKE),
        "max_requests": MAX_REQUESTS,
        "max_usd": 0,
        "judged_by": {
            str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in JUDGES
        },
        "requests": {case_id: fingerprint(prompt, model) for case_id, prompt in prompts.items()},
    }


def freeze(model: LocalModel, ledger: Ledger) -> None:
    if ledger.requests:
        raise Stop("requests were already sent, so the frozen version can no longer change")
    path = frozen_path(model)
    path.write_text(json.dumps(manifest(model, prepare()), indent=2) + "\n")
    print(f"Wrote {path}. Commit it.")


def check_frozen(model: LocalModel, prompts: dict[str, Prompt] | None = None) -> dict[str, str]:
    """The frozen requests, if the files (and the requests, if given) still match them."""
    path = frozen_path(model)
    if not path.exists():
        raise Stop(f"nothing is frozen yet for {model.name}")
    frozen = json.loads(path.read_text())
    now = manifest(model, prompts or {})
    different = [k for k in now if k != "requests" and now[k] != frozen.get(k)]
    if prompts and now["requests"] != frozen["requests"]:
        different.append("requests")
    if different:
        raise Stop(f"not the frozen version: {', '.join(different)}")
    requests: dict[str, str] = frozen["requests"]
    return requests


def check_file(model: LocalModel) -> Path:
    path = FILES / model.file
    if not path.exists():
        raise Stop(f"{model.name} is not downloaded. The runbook explains how")
    if not matches(path, {"bytes": model.bytes, "sha256": model.sha256}):
        raise Stop(f"{path} does not match its recorded hash")
    return path


def check_server(generator: LocalGenerator, path: Path) -> ServerInfo:
    """A name in a reply proves little, so compare the file that the server has open."""
    try:
        info = generator.server()
    except (GenerationUnavailable, InvalidGeneration) as error:
        raise Stop(f'the model server gave no answer ({error}). Start it, see "server"') from None
    if Path(info.model_path).resolve() != path.resolve():
        raise Stop("the server has loaded another file")
    if info.context_tokens < CONTEXT_TOKENS:
        raise Stop(f"the server needs --ctx-size {CONTEXT_TOKENS}")
    return info


def fetch(model: LocalModel) -> None:
    path = FILES / model.file
    if path.exists():
        check_file(model)
        print(f"{path}: already here and correct")
        return
    FILES.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".partial")
    missing = model.bytes - (partial.stat().st_size if partial.exists() else 0)
    if shutil.disk_usage(FILES).free < missing + SPARE_DISK_BYTES:
        raise Stop("too little free disk space: 10 GB must stay free after the download")
    print(f"Downloading {model.bytes / 1e9:.1f} GB from {model.repository}")
    done = subprocess.run(  # noqa: S603
        ["curl", "--fail", "--location", "--proto", "=https", "--proto-redir", "=https"]  # noqa: S607
        + ["--continue-at", "-", "--output", str(partial), model.url]
    )
    if done.returncode:
        raise Stop("the download stopped. The same command continues it")
    if not matches(partial, {"bytes": model.bytes, "sha256": model.sha256}):
        partial.unlink()
        raise Stop("the download did not match its recorded hash, so it was deleted")
    partial.replace(path)
    print(f"{path}: downloaded and verified")


def server_command(model: LocalModel) -> str:
    return " \\\n    ".join(
        [
            f'llama-server --model "{FILES / model.file}"',
            f"--alias {model.name} --host {HOST} --port {DEFAULT_PORT}",
            f"--ctx-size {CONTEXT_TOKENS} --parallel 1 --n-gpu-layers all --cache-ram 0",
            "--offline --no-ui --no-slots --cors-origins localhost",
        ]
    )


def status(ledger: Ledger) -> str:
    known = [e for e in ledger.of("finished") if e["input_tokens"] is not None]
    failed = [
        f"\n  request {e['number']}: {e['code']}, "
        + (", ".join(f"{k}={v}" for k, v in e["details"].items()) or "no details")
        for e in ledger.of("finished")
        if e["code"]
    ]
    return (
        f"Requests sent: {ledger.requests} of {MAX_REQUESTS}. Cost: $0."
        f"\nTokens: {sum(e['input_tokens'] for e in known)} in, "
        f"{sum(e['output_tokens'] for e in known)} out, for {len(known)} requests"
        f"\nFailed or unusable replies: {len(failed)}{''.join(failed)}"
    )


def next_stage(ledger: Ledger) -> str:
    return "smoke" if waiting(ledger, "smoke") else "rest"


def ready(model: LocalModel, ledger: Ledger) -> None:
    prompts = prepare()  # Checks the evidence and access of every case. Asks no model.
    check_frozen(model, prompts)
    check_committed()
    print(f"{model.name} ({model.licence}): the cases and frozen requests are correct.")
    print(f"\n{status(ledger)}\n")
    stage = next_stage(ledger)
    if not waiting(ledger, stage):
        print("Every case was sent. Nothing is left to run.")
        return
    if stage == "rest":
        check_gate(ledger)
    info = check_server(LocalGenerator(model.name), check_file(model))
    print(
        f"The server has the right file, and is build {info.build}."
        f"\nREADY for the {stage} stage: {len(waiting(ledger, stage))} questions. Run:\n"
        f"\n  uv run python ../../evaluations/answers/local_eval.py live {stage}"
        f" --model {model.name}"
    )


def live(model: LocalModel, ledger: Ledger, stage: str) -> None:
    frozen = check_frozen(model)
    check_committed()
    if stage == "rest":
        check_gate(ledger)
    todo = waiting(ledger, stage)
    if not todo:
        raise Stop("every case of this stage was already sent")
    adapter = LocalGenerator(model.name)
    info = check_server(adapter, check_file(model))
    ledger.add(
        "started",
        stage=stage,
        commit=git("rev-parse", "HEAD"),
        model=model.name,
        file_sha256=model.sha256,
        server_build=info.build,
        context_tokens=info.context_tokens,
    )
    stopped = run_stage(RecordedGenerator(adapter, ledger, frozen), stage, todo)
    ledger.add("ended", stage=stage, stopped=stopped)
    print(f"STOPPED EARLY: {stopped}." if stopped else f"The {stage} stage is complete.")
    print(f"\n{status(ledger)}\n")
    write_review(ledger)


def print_summary(ledger: Ledger) -> None:
    done = reviewed(ledger)
    if len(completed(ledger)) < len(slots("smoke")) + len(slots("rest")):
        print("INCOMPLETE: not every case has a result.\n")
    print(status(ledger) + "\n")
    for name, value in summarize(done).items():
        print(f"{name:52}{value}")
    print(f"{'Results that a person has not finished':52}{len(unreviewed(done))}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate a model on this computer.")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("fetch", "server", "freeze", "ready", "live", "review", "summary"):
        command = commands.add_parser(name)
        if name == "live":
            command.add_argument("stage", choices=("smoke", "rest"))
        command.add_argument("--model", choices=sorted(MODELS), required=True)
    args = parser.parse_args()
    model = MODELS[args.model]
    path = ledger_path(model)
    try:
        if args.command == "fetch":
            fetch(model)
        elif args.command == "server":
            print(server_command(model))
        elif args.command == "live":
            path.parent.parent.mkdir(parents=True, exist_ok=True)
            with Ledger.open(path) as ledger:
                live(model, ledger, args.stage)
        elif args.command in ("freeze", "ready"):
            {"freeze": freeze, "ready": ready}[args.command](model, Ledger.read(path))
        else:
            {"review": write_review, "summary": print_summary}[args.command](Ledger.read(path))
    except Stop as reason:
        raise SystemExit(f"NOT READY: {reason}.") from None


if __name__ == "__main__":
    main()

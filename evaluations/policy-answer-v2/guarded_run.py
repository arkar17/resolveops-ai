"""Sends the approved requests in small batches, and only while the Mac has enough memory.

It is not part of the frozen version. The requests, the checks, the approval, the ledger and the
order of the cases all come from v2_eval.py, without any change. From apps/api:

    uv run python ../../evaluations/policy-answer-v2/guarded_run.py memory
    uv run python ../../evaluations/policy-answer-v2/guarded_run.py batch 20

Use "memory" before the model starts. It says if the model may be loaded, and saves the reading.
"batch" sends up to 20 requests with the model running, and needs that reading. It
looks at the memory before each request and every two seconds between. If memory is critical, no
further request is sent. A request that is already running may finish, because it is never sent
again. The next batch continues with the first case that was not sent.
"""

import argparse
import csv
import json
import re
import subprocess
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import v2_eval
from resolveops_api.generation import Generation, Prompt
from resolveops_api.local_provider import LocalGenerator
from spend_ledger import Ledger, Stop

CRITICAL = 4  # Of the macOS levels 1 (normal), 2 (warning) and 4 (critical).
GB = 1_000_000_000
# The runbook estimates 6.6 GiB (7.1 GB) for Granite. The rest is for macOS and the runner.
NEEDED_TO_LOAD = 9 * GB
SWAP_GROWTH = 1 * GB
MAX_BATCH = 20
BASELINE_AGE = timedelta(hours=2)
SECONDS = 2.0


@dataclass(frozen=True)
class Memory:
    pressure: int
    available: int  # Bytes that macOS can give away without swapping: free, and cached files.
    swap: int


Reader = Callable[[], Memory]


def read_memory() -> Memory:
    """Any problem stops the run, because an unknown state is not a safe one."""
    try:
        pressure = int(_output("sysctl", "-n", "kern.memorystatus_vm_pressure_level"))
        swap = re.search(r"used = ([\d.]+)M", _output("sysctl", "-n", "vm.swapusage"))
        stat = _output("vm_stat")
        size = re.search(r"page size of (\d+) bytes", stat)
        pages = [
            re.search(rf"{name}:\s+(\d+)\.", stat) for name in ("Pages free", "File-backed pages")
        ]
        if not swap or not size or not all(pages):
            raise ValueError
        available = sum(int(p[1]) for p in pages if p) * int(size[1])
        return Memory(pressure, available, round(float(swap[1]) * 1024 * 1024))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise Stop("the memory could not be read") from error


def _output(*command: str) -> str:
    return subprocess.run(  # noqa: S603
        command, capture_output=True, text=True, check=True, timeout=10
    ).stdout


# --- Before the model starts ---


def may_load(now: Memory) -> str | None:
    if now.pressure != 1:
        return "the memory pressure is not normal"
    if now.available < NEEDED_TO_LOAD:
        return f"{now.available / GB:.1f} GB are available, and {NEEDED_TO_LOAD / GB:.0f} needed"
    return None


def save_baseline(path: Path, now: Memory) -> None:
    problem = may_load(now)
    saved = {"at": datetime.now(UTC).isoformat(), "problem": problem, **asdict(now)}
    path.write_text(json.dumps(saved, indent=2) + "\n")
    print(json.dumps(saved, indent=2))
    if problem:
        raise Stop(f"do not load the model: {problem}")
    print("The model may be loaded.")


def load_baseline(path: Path) -> Memory:
    if not path.exists():
        raise Stop('run "memory" before the model starts')
    saved = json.loads(path.read_text())
    if saved["problem"]:
        raise Stop(f"the last reading was not good enough: {saved['problem']}")
    if datetime.now(UTC) - datetime.fromisoformat(saved["at"]) > BASELINE_AGE:
        raise Stop('the last reading is too old. Stop the model and run "memory" again')
    return Memory(saved["pressure"], saved["available"], saved["swap"])


# --- During a batch ---


class Guard:
    """Remembers the first problem. A short critical moment between two requests also counts."""

    def __init__(self, baseline: Memory, read: Reader, log: Path) -> None:
        self.baseline, self.read, self.log = baseline, read, log
        self.problem: str | None = None
        self.lock = threading.Lock()

    def look(self, event: str) -> None:
        with self.lock:
            try:
                now = self.read()
            except Stop as reason:
                self.problem = self.problem or str(reason)
                return
            if now.pressure >= CRITICAL:
                self.problem = self.problem or "the memory pressure is critical"
            elif now.swap - self.baseline.swap > SWAP_GROWTH:
                self.problem = self.problem or "swap grew by more than 1 GB"
            new = not self.log.exists()
            with self.log.open("a", newline="") as file:
                writer = csv.writer(file)
                if new:
                    writer.writerow(["at", "event", "pressure", "available_bytes", "swap_bytes"])
                at = datetime.now(UTC).isoformat()
                writer.writerow([at, event, now.pressure, now.available, now.swap])

    @contextmanager
    def watching(self, seconds: float = SECONDS) -> Iterator[None]:
        done = threading.Event()

        def watch() -> None:
            while not done.wait(seconds):
                self.look("watch")

        thread = threading.Thread(target=watch, daemon=True)
        thread.start()
        try:
            yield
        finally:
            done.set()
            thread.join()


class GuardedGenerator(v2_eval.RecordedGenerator):
    """Decides before the frozen code reserves a request, so a stop costs no request."""

    def __init__(
        self,
        inner: LocalGenerator,
        ledger: Ledger,
        frozen: dict[str, str],
        guard: Guard,
        size: int,
    ) -> None:
        super().__init__(inner, ledger, frozen)
        self.guard, self.left = guard, size

    def generate(self, prompt: Prompt) -> Generation:
        if self.left == 0:
            raise Stop("the batch is complete")
        self.guard.look(f"before {self.slot['id']} {self.slot['repeat']}")
        if self.guard.problem:
            raise Stop(f"{self.guard.problem}, so nothing more was sent")
        self.left -= 1
        return super().generate(prompt)


def run_batch(generator: GuardedGenerator, stage: str = "rest") -> str | None:
    with generator.guard.watching():
        return v2_eval.run_stage(generator, stage)


def batch(size: int) -> None:
    v2_eval.check_approval()
    folder = v2_eval.LEDGER.parent
    baseline = load_baseline(folder / "memory-baseline.json")
    with Ledger.open(v2_eval.LEDGER) as ledger:
        frozen = v2_eval.check_live(ledger, "rest")
        guard = Guard(baseline, read_memory, folder / "resources.csv")
        guard.look("batch start")
        if guard.problem:
            raise Stop(f"{guard.problem}, so nothing was sent")
        details: dict[str, Any] = {"stage": "rest", "model": v2_eval.MODEL.name, "batch": size}
        ledger.add("started", commit=v2_eval.git("rev-parse", "HEAD"), **details)
        inner = LocalGenerator(v2_eval.MODEL.name)
        stopped = run_batch(GuardedGenerator(inner, ledger, frozen, guard, size))
        ledger.add("ended", stage="rest", stopped=stopped)
        v2_eval.write_review(ledger)
        print(f"Stopped: {stopped}." if stopped else "Every request was sent.")
        print(f"Sent: {ledger.requests}. Left: {len(v2_eval.waiting(ledger, 'rest'))}.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the approved evaluation in safe batches.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("memory")
    commands.add_parser("batch").add_argument("size", type=int, choices=range(1, MAX_BATCH + 1))
    args = parser.parse_args()
    try:
        if args.command == "memory":
            save_baseline(v2_eval.LEDGER.parent / "memory-baseline.json", read_memory())
        else:
            batch(args.size)
    except Stop as reason:
        raise SystemExit(f"STOPPED: {reason}.") from None


if __name__ == "__main__":
    main()

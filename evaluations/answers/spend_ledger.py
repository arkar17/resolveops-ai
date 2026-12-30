"""The permanent record of paid requests, and the only way to send one.

Each request is written to the ledger, with the highest amount that it can cost, BEFORE it is
sent. The amount is never given back, not even if the request fails or costs less. A crash, a
restart or a second terminal therefore cannot reserve more than the ceilings allow.

The highest amount depends on ADDED_TOKENS, which is an assumption. If it is too low, a request
can cost more than its reservation, and we learn this only after it has finished. Then no
further request is sent, not even after a restart.

Never edit or delete the ledger file. Without it, the runner forgets what was spent.
"""

import fcntl
import hashlib
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from resolveops_api.answers import InvalidGeneration, Usage
from resolveops_api.anthropic_provider import MAX_OUTPUT_TOKENS, request_body
from resolveops_api.generation import Generation, GenerationUnavailable, Generator, Prompt

MODEL = "claude-haiku-5-5"
# Billionths of a US dollar for one token, so that sums are exact: $0.10 and $0.50 per million
# tokens, for prompts of up to 100,000 tokens and global processing. Checked on 2026-12-28 at
# https://platform.claude.com/docs/en/about-claude/pricing
INPUT_NANO_USD, OUTPUT_NANO_USD = 100, 500
PRICES_CHECKED = "2026-12-28"
LONG_PROMPT_TOKENS = 100_000  # Above this, both prices are five times higher.
# The API adds instructions for JSON output and for thinking. Their size is not published, so
# this is an assumption.
ADDED_TOKENS = 3_000
NANO = 1_000_000_000


class Stop(Exception):
    """No further request may be sent. The text is safe to show and store."""


def wire(prompt: Prompt) -> bytes:
    return json.dumps(request_body(prompt, MODEL), ensure_ascii=False, sort_keys=True).encode()


def fingerprint(prompt: Prompt) -> str:
    """Changes if anything in the request changes, including the model and its settings."""
    return hashlib.sha256(wire(prompt)).hexdigest()


def highest_input(prompt: Prompt) -> int:
    """A token is at least one byte, so the size in bytes is an upper limit."""
    return len(wire(prompt)) + ADDED_TOKENS


def cost(input_tokens: int, output_tokens: int) -> int:
    return input_tokens * INPUT_NANO_USD + output_tokens * OUTPUT_NANO_USD


def highest_cost(prompt: Prompt) -> int:
    tokens = highest_input(prompt)
    if tokens > LONG_PROMPT_TOKENS:
        raise Stop("a prompt could reach the higher price for long prompts")
    return cost(tokens, MAX_OUTPUT_TOKENS)


@dataclass
class Ledger:
    path: Path
    entries: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    @contextmanager
    def open(cls, path: Path) -> Iterator[Ledger]:
        """Only one process at a time can hold the ledger."""
        path.parent.mkdir(exist_ok=True)
        with path.open("a+") as file:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Stop("another run is using the ledger") from None
            yield cls.read(path)

    @classmethod
    def read(cls, path: Path) -> Ledger:
        text = path.read_text() if path.exists() else ""
        if not text and (path.parent / "review.json").exists():
            raise Stop(f"{path} is missing, but there are results. Restore it from Git")
        try:
            entries = [json.loads(line) for line in text.splitlines()]
        except ValueError:
            entries = []
        if text and (not entries or not text.endswith("\n")):
            raise Stop(f"{path} is damaged. Do not delete it. Compare it with the Console first")
        return cls(path, entries)

    def of(self, event: str) -> list[dict[str, Any]]:
        return [e for e in self.entries if e["event"] == event]

    @property
    def requests(self) -> int:
        return len(self.of("reserved"))

    @property
    def reserved(self) -> int:
        return sum(e["nano_usd"] for e in self.of("reserved"))

    def check_assumptions(self) -> None:
        for entry in self.of("assumption_broken"):
            raise Stop(f"{entry['reason']}. The budget needs a new calculation and approval")

    def add(self, event: str, **values: Any) -> None:
        entry = {"event": event, "at": datetime.now(UTC).isoformat(), **values}
        with self.path.open("a") as file:
            file.write(json.dumps(entry, ensure_ascii=False) + "\n")
            file.flush()
            os.fsync(file.fileno())  # On disk before anything else happens.
        self.entries.append(entry)


class LedgerGenerator:
    """Passes a prompt on only if it is frozen, and only after reserving its highest cost."""

    provider = "anthropic"
    model = MODEL

    def __init__(
        self,
        inner: Generator,
        ledger: Ledger,
        frozen: dict[str, str],
        max_requests: int,
        max_nano_usd: int,
    ) -> None:
        self.inner, self.ledger, self.frozen = inner, ledger, frozen
        self.max_requests, self.max_nano_usd = max_requests, max_nano_usd
        self.slot: dict[str, Any] = {}  # The case and repeat that the next request is for.
        self.stop: str | None = None  # Set after a reply that means "send nothing more".

    def generate(self, prompt: Prompt) -> Generation:
        if self.stop:
            raise Stop(self.stop)
        self.ledger.check_assumptions()
        if fingerprint(prompt) != self.frozen[self.slot["id"]]:
            raise Stop("this request differs from the frozen one")
        amount = highest_cost(prompt)
        if self.ledger.requests + 1 > self.max_requests:
            raise Stop("the request ceiling was reached")
        if self.ledger.reserved + amount > self.max_nano_usd:
            raise Stop("the next request could pass the spending ceiling")
        number = self.ledger.requests + 1
        self.ledger.add("reserved", number=number, nano_usd=amount, **self.slot)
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
        self.ledger.add(
            "finished",
            number=number,
            code=code,
            model=usage.model if usage else None,
            input_tokens=usage.input_tokens if usage else None,
            output_tokens=usage.output_tokens if usage else None,
        )
        broken = None
        # A declined or unusable answer is a result. Anything else is a technical problem, and
        # sending the next request would probably only waste it.
        if usage is None:
            self.stop = f"request {number} failed ({code or 'no usage reported'})"
        elif not usage.model.startswith(MODEL):  # A date may follow the name.
            broken = f"request {number} was answered by another model"
        elif usage.input_tokens > highest_input(prompt) or usage.output_tokens > MAX_OUTPUT_TOKENS:
            broken = f"request {number} used more tokens than were reserved"
        if broken:
            self.stop = broken
            self.ledger.add("assumption_broken", number=number, reason=broken)

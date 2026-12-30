"""One ID for each request, structured log lines, and metrics.

The ID is made here and sent to the commerce service, so one search finds the work of both. Logs
and metrics have codes, times and record IDs. They never have a question, a policy text, a customer
reply, a token or the values of a record. Metrics also have no organization, user, case or order,
so they do not show who works on what.
"""

import json
import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from prometheus_client import CollectorRegistry, Counter, Histogram, generate_latest

# Empty outside a request, for example in the indexer. Worker threads get a copy of it.
current_request: ContextVar[str | None] = ContextVar("current_request", default=None)
REQUEST_ID_HEADER = "X-Request-ID"


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": record.getMessage(),
        }
        request_id = current_request.get()
        if request_id is not None:
            entry["request_id"] = request_id
        return json.dumps(entry | getattr(record, "fields", {}))


def fields(**values: Any) -> dict[str, Any]:
    """For the "extra" argument of a log call."""
    return {"fields": values}


# Their own registry: only what is listed here, and nothing about the process or the computer.
REGISTRY = CollectorRegistry()
SECONDS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 3, 5, 10)
INVESTIGATIONS = Histogram(
    "resolveops_investigation_duration_seconds",
    "Reading the records and policies and applying the rules, by purpose and result.",
    ["purpose", "result"],
    buckets=SECONDS,
    registry=REGISTRY,
)
TOOL_CALLS = Histogram(
    "resolveops_tool_call_duration_seconds",
    "Lookups in the commerce service, by tool and outcome.",
    ["tool", "outcome"],
    buckets=SECONDS,
    registry=REGISTRY,
)
TOOL_FAILURES = Counter(
    "resolveops_tool_failures_total",
    "Lookups without a usable answer, by tool and cause. A record that does not exist is an "
    "answer, not a failure.",
    ["tool", "failure"],
    registry=REGISTRY,
)
EXPLANATIONS = Histogram(
    "resolveops_explanation_duration_seconds",
    "Experimental policy explanations, by provider and status.",
    ["provider", "status"],
    buckets=(0.01, 0.1, 1, 5, 10, 20, 30, 60, 120, 300),
    registry=REGISTRY,
)


def metrics_text() -> bytes:
    return generate_latest(REGISTRY)


class Timer:
    def __init__(self) -> None:
        self._start = time.perf_counter()
        self._end: float | None = None

    def stop(self) -> None:
        self._end = time.perf_counter()

    @property
    def seconds(self) -> float:
        return (self._end or time.perf_counter()) - self._start

    @property
    def ms(self) -> float:
        return round(self.seconds * 1000, 1)


@contextmanager
def timed() -> Iterator[Timer]:
    timer = Timer()
    try:
        yield timer
    finally:
        timer.stop()

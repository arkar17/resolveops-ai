"""One JSON line for each request and each tool call, with the request ID of ResolveOps.

The ID connects the lines of both services. It is only a label: it comes from outside, so it must
have the exact form of ResolveOps, and nothing is decided with it. No line has an order number, a
record, a token or an address of a database.
"""

import json
import logging
import re
import sys
import time
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("commerce.request")
REQUEST_ID = re.compile(r"req_[0-9a-f]{24}")
current_request: ContextVar[str | None] = ContextVar("current_request", default=None)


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


def configure_logging() -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    # The libraries report only problems. Their normal lines would repeat ours.
    for name, level in (("commerce", logging.INFO), ("mcp", logging.WARNING)):
        named = logging.getLogger(name)
        named.handlers = [handler]
        named.setLevel(level)
        named.propagate = False


def fields(**values: Any) -> dict[str, Any]:
    """For the "extra" argument of a log call."""
    return {"fields": values}


def since(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)


class RequestLog:
    """Outside the authentication, so a refused request also gets a line."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        # The health check runs every few seconds and would hide the rest.
        if scope["type"] != "http" or scope["path"] == "/healthz":
            await self.app(scope, receive, send)
            return
        given = Headers(scope=scope).get("x-request-id", "")
        context = current_request.set(given if REQUEST_ID.fullmatch(given) else None)
        start, status = time.perf_counter(), 500

        async def watch(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, watch)
        finally:
            level = logging.WARNING if status in (401, 403) else logging.INFO
            logger.log(level, "request", extra=fields(status=status, duration_ms=since(start)))
            current_request.reset(context)

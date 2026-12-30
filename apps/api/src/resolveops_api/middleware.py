import logging
import secrets
import sys

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from resolveops_api.errors import error_json
from resolveops_api.observability import (
    REQUEST_ID_HEADER,
    JsonFormatter,
    current_request,
    fields,
    timed,
)

logger = logging.getLogger("resolveops.request")


def configure_logging() -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger("resolveops")
    root.handlers = [handler]
    root.setLevel(logging.INFO)
    root.propagate = False


# One 256 KiB file, with room for the form around it.
MAX_BODY_BYTES = 320 * 1024


def body_problem(headers: Headers) -> tuple[int, str, str] | None:
    """Refuse large bodies before reading them. The web server enforces Content-Length."""
    if "transfer-encoding" in headers:
        return 411, "length_required", "The request must state its length."
    length = headers.get("content-length", "0")
    if not length.isdecimal() or int(length) > MAX_BODY_BYTES:
        return 413, "too_large", "The request is too large. Files can be up to 256 KiB."
    return None


class RequestMiddleware:
    """Adds a request ID, blocks cross-site writes and logs one line for each request."""

    def __init__(self, app: ASGIApp, allowed_origins: frozenset[str]) -> None:
        self.app = app
        self.allowed_origins = allowed_origins

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Always generated here. A client-supplied ID could forge log entries.
        request_id = f"req_{secrets.token_hex(12)}"
        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        context = current_request.set(request_id)
        status = 500

        async def send_with_headers(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers[REQUEST_ID_HEADER] = request_id
                headers["X-Content-Type-Options"] = "nosniff"
                headers.setdefault("Cache-Control", "no-store")
            await send(message)

        with timed() as timer:
            try:
                await self._answer(scope, receive, send_with_headers, request_id)
            finally:
                # The path has no query string, body, cookie or user name.
                logger.info(
                    "request",
                    extra=fields(
                        request_id=request_id,
                        method=scope["method"],
                        path=scope["path"],
                        status=status,
                        # Says why, for example "permission_denied". Only for refused requests.
                        **({"error": state["error_code"]} if "error_code" in state else {}),
                        duration_ms=timer.ms,
                    ),
                )
                current_request.reset(context)

    async def _answer(self, scope: Scope, receive: Receive, send: Send, request_id: str) -> None:
        origin = Headers(scope=scope).get("origin")
        is_write = scope["method"] not in {"GET", "HEAD", "OPTIONS"}
        problem = None
        if is_write and origin not in self.allowed_origins:
            problem = (403, "origin_not_allowed", "This request origin is not allowed.")
        elif is_write:
            problem = body_problem(Headers(scope=scope))
        if problem is None:
            await self.app(scope, receive, send)
            return
        scope["state"]["error_code"] = problem[1]
        await error_json(request_id, *problem)(scope, receive, send)

"""Reads records from the commerce service through MCP.

Each lookup is one call with its own short token. The token names the organization of the session
and is signed, so the service does not have to trust an argument. The answer is checked again here:
another organization, another order or an unknown value is never used.

Every failure gives "unavailable" or "invalid", and never "not found" or "no events".
"""

import logging
import time
from collections.abc import Callable, Sequence
from datetime import date
from typing import Any, Literal

import anyio
import httpx2
import jwt
from mcp import Client
from mcp.client.oauth import AuthorizationRequiredError, BearerAuth, OAuthError
from mcp.client.streamable_http import streamable_http_client
from mcp.types import TextContent
from pydantic import AwareDatetime, BaseModel, ValidationError

from resolveops_api.observability import (
    REQUEST_ID_HEADER,
    TOOL_CALLS,
    TOOL_FAILURES,
    current_request,
    fields,
    timed,
)
from resolveops_api.records import (
    DeliveryEvent,
    Events,
    EventType,
    Failure,
    FulfilmentStatus,
    Lookup,
    LookupStatus,
    Order,
    Payment,
    PaymentStatus,
    found,
)

logger = logging.getLogger("resolveops.commerce")
PROTOCOL = "2026-07-28"
CLIENT, AUDIENCE, SCOPE = "resolveops-api", "resolveops-commerce", "commerce:read"
TOKEN_SECONDS = 60
# What the service says when its own list does not give us this organization (server.py there).
NOT_ALLOWED = "Not allowed."


class _Answer(BaseModel):
    status: Literal["found", "not_found"]


class _Order(BaseModel):
    org_id: str
    order_id: str
    promised_delivery_date: date
    fulfilment_status: FulfilmentStatus


class _Payment(BaseModel):
    org_id: str
    order_id: str
    payment_id: str
    status: PaymentStatus
    status_reason: str | None


class _Event(BaseModel):
    org_id: str
    order_id: str
    event_id: str
    type: EventType
    occurred_at: AwareDatetime
    location: str | None
    proof_of_delivery_ref: str | None


class _OrderAnswer(_Answer):
    order: _Order | None


class _PaymentAnswer(_Answer):
    payment: _Payment | None


class _EventsAnswer(_Answer):
    # Required, so that an answer without it is not read as "no events".
    events: list[_Event]


class WrongRecord(Exception):
    """The service answered with a record that was not asked for."""


class NoAnswer(Exception):
    """Why a call gave nothing. The details are only names of error types."""

    def __init__(self, failure: Failure, details: Sequence[str] = ()) -> None:
        super().__init__(failure.value)
        self.failure, self.details = failure, list(details)


class CommerceClient:
    """The connection settings. One for the application."""

    def __init__(self, url: str | None, secret: str | None, timeout_seconds: float) -> None:
        self._url, self._secret, self._timeout = url, secret, timeout_seconds

    def for_organization(self, org_id: str) -> CommerceRecords:
        return CommerceRecords(self, org_id)

    def call(self, org_id: str, tool: str, order_id: str) -> dict[str, Any]:
        """The structured answer. Raises NoAnswer."""
        if self._url is None or self._secret is None:
            raise NoAnswer(Failure.NOT_CONFIGURED)
        token = self._token(self._secret, org_id)
        try:
            # Requests run in worker threads, so there is no other event loop here.
            return anyio.run(self._call, self._url, token, tool, order_id)
        except Exception as error:  # The client wraps network errors in groups of many types.
            causes = _causes(error)
            for cause in causes:
                if isinstance(cause, NoAnswer):
                    raise cause from None
            # Only the types: a message could contain an address or a part of the answer.
            raise NoAnswer(_why(causes), sorted({type(c).__name__ for c in causes})) from None

    async def _call(self, url: str, token: str, tool: str, order_id: str) -> dict[str, Any]:
        request_id = current_request.get()
        # The limit covers connecting, sending and reading together.
        with anyio.fail_after(self._timeout):
            async with (
                # Plain HTTP is only for the private network of Compose. config.py refuses it
                # elsewhere. No proxy, so the token goes only to the service.
                httpx2.AsyncClient(
                    auth=BearerAuth(token, allow_insecure_http=True),
                    headers={REQUEST_ID_HEADER: request_id} if request_id else {},
                    timeout=self._timeout,
                    trust_env=False,
                ) as http,
                Client(
                    streamable_http_client(url, http_client=http),
                    mode=PROTOCOL,
                    cache=None,
                    validate_tool_results=False,
                ) as client,
            ):
                result = await client.call_tool(tool, {"order_id": order_id})
        if result.is_error or result.structured_content is None:
            said = " ".join(c.text for c in result.content if isinstance(c, TextContent))
            raise NoAnswer(Failure.DENIED if NOT_ALLOWED in said else Failure.TOOL_ERROR)
        answer: dict[str, Any] = result.structured_content
        return answer

    @staticmethod
    def _token(secret: str, org_id: str) -> str:
        now = int(time.time())
        claims = {
            "iss": CLIENT,
            "aud": AUDIENCE,
            "scope": SCOPE,
            "org_id": org_id,
            "iat": now,
            "exp": now + TOKEN_SECONDS,
        }
        return jwt.encode(claims, secret, algorithm="HS256")


def _why(causes: Sequence[BaseException]) -> Failure:
    kinds: list[tuple[Any, Failure]] = [
        (AuthorizationRequiredError | OAuthError, Failure.DENIED),
        (TimeoutError | httpx2.TimeoutException, Failure.TIMEOUT),
        (httpx2.TransportError, Failure.UNREACHABLE),
    ]
    for kind, failure in kinds:
        if any(isinstance(cause, kind) for cause in causes):
            return failure
    return Failure.TOOL_ERROR


def _causes(error: BaseException) -> list[BaseException]:
    if isinstance(error, BaseExceptionGroup):
        return [cause for inner in error.exceptions for cause in _causes(inner)]
    return [error]


# These need a person. The others can end by themselves.
_LEVELS = {
    Failure.DENIED: logging.ERROR,
    Failure.NOT_CONFIGURED: logging.ERROR,
    Failure.INVALID_ANSWER: logging.ERROR,
}


class CommerceRecords:
    """The three lookups for one organization."""

    def __init__(self, client: CommerceClient, org_id: str) -> None:
        self._client, self._org_id = client, org_id

    def _look[T](self, tool: str, order_id: str, read: Callable[[Any], T | None]) -> Lookup[T]:
        with timed() as timer:
            details: list[str] = []
            try:
                lookup = self._read(tool, order_id, read)
            except NoAnswer as error:
                details = error.details
                lookup = Lookup(LookupStatus.UNAVAILABLE, failure=error.failure)
        failure = lookup.failure
        TOOL_CALLS.labels(tool, lookup.status).observe(timer.seconds)
        if failure is not None:
            TOOL_FAILURES.labels(tool, failure).inc()
        logger.log(
            _LEVELS.get(failure, logging.WARNING) if failure else logging.INFO,
            "tool call",
            extra=fields(
                tool=tool,
                outcome=lookup.status.value,
                failure=failure and failure.value,
                **({"exceptions": details} if details else {}),
                duration_ms=timer.ms,
            ),
        )
        return lookup

    def _read[T](self, tool: str, order_id: str, read: Callable[[Any], T | None]) -> Lookup[T]:
        answer = self._client.call(self._org_id, tool, order_id)
        try:
            if _Answer.model_validate(answer).status == "not_found":
                return Lookup(LookupStatus.NOT_FOUND)
            record = read(answer)
        except ValidationError, WrongRecord:
            record = None
        if record is None:
            return Lookup(LookupStatus.INVALID, failure=Failure.INVALID_ANSWER)
        return found(record)

    def _check(self, record: _Order | _Payment | _Event, order_id: str) -> None:
        if (record.org_id, record.order_id) != (self._org_id, order_id):
            raise WrongRecord

    def order(self, order_id: str) -> Lookup[Order]:
        def read(answer: Any) -> Order | None:
            row = _OrderAnswer.model_validate(answer).order
            if row is None:
                return None
            self._check(row, order_id)
            return Order(
                row.org_id, row.order_id, row.promised_delivery_date, row.fulfilment_status
            )

        return self._look("get_order", order_id, read)

    def payment(self, order_id: str) -> Lookup[Payment]:
        def read(answer: Any) -> Payment | None:
            row = _PaymentAnswer.model_validate(answer).payment
            if row is None:
                return None
            self._check(row, order_id)
            return Payment(row.org_id, row.order_id, row.payment_id, row.status, row.status_reason)

        return self._look("get_payment", order_id, read)

    def delivery_events(self, order_id: str) -> Lookup[Events]:
        def read(answer: Any) -> Events:
            rows = _EventsAnswer.model_validate(answer).events
            for row in rows:
                self._check(row, order_id)
            events = [
                DeliveryEvent(
                    row.org_id,
                    row.order_id,
                    row.event_id,
                    row.type,
                    row.occurred_at,
                    row.location,
                    row.proof_of_delivery_ref,
                )
                for row in rows
            ]
            return tuple(sorted(events, key=lambda e: (e.occurred_at, e.event_id)))

        return self._look("get_delivery_events", order_id, read)

"""The MCP server: three read-only tools, and nothing that writes.

A tool takes only an order number. The organization comes from the signed token of the request, so
no argument can choose another one. An order of another organization looks the same as one that does
not exist.
"""

import logging
import time
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from datetime import date, datetime
from typing import Annotated, Any, Literal

from anyio import to_thread
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from psycopg import Connection, Error
from psycopg.rows import DictRow
from psycopg_pool import PoolTimeout
from pydantic import AnyHttpUrl, BaseModel, Field
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from commerce.config import Settings
from commerce.logs import RequestLog, configure_logging, fields, since
from commerce.store import NotAllowed, Store, find_events, find_order, find_payment
from commerce.tokens import SCOPE, SignedTokens

logger = logging.getLogger("commerce.tools")
READ_ONLY = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)
OrderId = Annotated[str, Field(min_length=1, max_length=64, description="For example NS-1001.")]


class OrderRecord(BaseModel):
    org_id: str
    order_id: str
    placed_at: datetime
    promised_delivery_date: date
    fulfilment_status: str
    updated_at: datetime


class PaymentRecord(BaseModel):
    org_id: str
    order_id: str
    payment_id: str
    status: str
    status_reason: str | None
    updated_at: datetime


class DeliveryEventRecord(BaseModel):
    org_id: str
    order_id: str
    event_id: str
    type: str
    occurred_at: datetime
    recorded_at: datetime
    location: str | None
    proof_of_delivery_ref: str | None


class OrderResult(BaseModel):
    status: Literal["found", "not_found"]
    order: OrderRecord | None = None


class PaymentResult(BaseModel):
    status: Literal["found", "not_found"]
    payment: PaymentRecord | None = None


class DeliveryEventsResult(BaseModel):
    """ "found" with an empty list means that the order exists and has no events."""

    status: Literal["found", "not_found"]
    events: list[DeliveryEventRecord] = []


class Tools:
    def __init__(self, store: Store) -> None:
        self._store = store

    @contextmanager
    def _reading(self, tool: str) -> Iterator[tuple[Connection[DictRow], str]]:
        token = get_access_token()
        # The server refuses requests without a valid token before this. Checked again on purpose.
        if token is None or SCOPE not in token.scopes or not token.claims:
            raise ToolError("Not allowed.")
        org_id: str = token.claims["org_id"]
        result, level, start = "answered", logging.INFO, time.perf_counter()
        problem: str | None = None
        try:
            with self._store.reading(token.client_id, org_id) as db:
                yield db, org_id
        except NotAllowed:
            result, level = "access_denied", logging.WARNING
            # ResolveOps recognises these words. See docs/data-contracts.md, section 2.
            raise ToolError("Not allowed.") from None
        except (Error, PoolTimeout) as error:
            result, level, problem = "failed", logging.ERROR, type(error).__name__
            raise ToolError("The records could not be read.") from None
        finally:
            logger.log(
                level,
                "tool call",
                extra=fields(
                    tool=tool,
                    client=token.client_id,
                    org_id=org_id,
                    outcome=result,
                    exception=problem,
                    duration_ms=since(start),
                ),
            )

    def get_order(self, order_id: OrderId) -> OrderResult:
        """The order: its status and promised delivery date."""
        with self._reading("get_order") as (db, org_id):
            row = find_order(db, org_id, order_id)
        if row is None:
            return OrderResult(status="not_found")
        return OrderResult(status="found", order=OrderRecord(**row))

    def get_payment(self, order_id: OrderId) -> PaymentResult:
        """The payment of an order."""
        with self._reading("get_payment") as (db, org_id):
            row = find_payment(db, org_id, order_id)
        if row is None:
            return PaymentResult(status="not_found")
        return PaymentResult(status="found", payment=PaymentRecord(**row))

    def get_delivery_events(self, order_id: OrderId) -> DeliveryEventsResult:
        """The delivery events of an order, oldest first."""
        with self._reading("get_delivery_events") as (db, org_id):
            if find_order(db, org_id, order_id) is None:
                return DeliveryEventsResult(status="not_found")
            rows = find_events(db, org_id, order_id)
        return DeliveryEventsResult(
            status="found", events=[DeliveryEventRecord(**row) for row in rows]
        )


def create_app(settings: Settings | None = None) -> Starlette:
    settings = settings or Settings()
    configure_logging()
    store = Store(settings.database_url.get_secret_value())
    tools = Tools(store)
    server: MCPServer[Any] = MCPServer(
        "ResolveOps commerce",
        instructions="Fictional order, payment and delivery records. Read-only.",
        version="0.1.0",
        token_verifier=SignedTokens(settings.client_secret.get_secret_value()),
        auth=AuthSettings(
            # Required by the SDK, and not published: there is no sign-in server. The two services
            # share a secret, and tokens.py checks the issuer and the audience.
            issuer_url=AnyHttpUrl("https://resolveops.invalid"),
            resource_server_url=None,
            required_scopes=[SCOPE],
        ),
        subscriptions=False,
    )
    every: list[Callable[..., Any]] = [
        tools.get_order,
        tools.get_payment,
        tools.get_delivery_events,
    ]
    for tool in every:
        server.tool(annotations=READ_ONLY, structured_output=True)(tool)

    async def health(_: Request) -> Response:
        """Without a token, so it says only whether the database can be read."""
        try:
            ready = await to_thread.run_sync(store.ready)
        except Error, PoolTimeout:
            ready = False
        return JSONResponse({"status": "ok" if ready else "not_ready"}, 200 if ready else 503)

    server.custom_route("/healthz", methods=["GET"])(health)
    app = server.streamable_http_app(
        json_response=True,
        stateless_http=True,
        max_request_body_size=16_384,
        transport_security=TransportSecuritySettings(
            allowed_hosts=[h.strip() for h in settings.allowed_hosts.split(",") if h.strip()]
        ),
    )
    app.add_middleware(RequestLog)
    inner = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(running: Starlette) -> AsyncIterator[Any]:
        store.open()
        try:
            async with inner(running) as state:
                yield state
        finally:
            store.close()

    app.router.lifespan_context = lifespan
    return app

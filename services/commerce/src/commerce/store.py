"""Reads the commerce database for one client and one organization at a time."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from psycopg import Connection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import ConnectionPool

SCHEMA_VERSION = 1


class NotAllowed(Exception):
    """This client may not read this organization."""


class Store:
    def __init__(self, url: str) -> None:
        # Short limits: ResolveOps waits only a few seconds for an answer.
        self._pool: ConnectionPool[Connection[DictRow]] = ConnectionPool(
            url,
            min_size=0,
            max_size=8,
            timeout=2,
            open=False,
            check=ConnectionPool.check_connection,
            kwargs={
                "row_factory": dict_row,
                "connect_timeout": 2,
                "options": "-c statement_timeout=2000 -c default_transaction_read_only=on",
            },
        )

    def open(self) -> None:
        self._pool.open()

    def close(self) -> None:
        self._pool.close()

    def ready(self) -> bool:
        with self._pool.connection() as db:
            row = db.execute("SELECT max(version) AS version FROM schema_versions").fetchone()
        return row is not None and row["version"] == SCHEMA_VERSION

    @contextmanager
    def reading(self, client_id: str, org_id: str) -> Iterator[Connection[DictRow]]:
        """One transaction. Row-level security uses the same two values."""
        with self._pool.connection() as db:
            db.execute(
                "SELECT set_config('commerce.client_id', %s, true),"
                " set_config('commerce.org_id', %s, true)",
                [client_id, org_id],
            )
            allowed = db.execute(
                "SELECT 1 FROM client_organizations WHERE client_id = %s AND org_id = %s",
                [client_id, org_id],
            ).fetchone()
            if allowed is None:
                raise NotAllowed
            yield db


def find_order(db: Connection[DictRow], org_id: str, order_id: str) -> dict[str, Any] | None:
    return db.execute(
        "SELECT org_id, order_id, placed_at, promised_delivery_date, fulfilment_status, updated_at"
        " FROM orders WHERE org_id = %s AND order_id = %s",
        [org_id, order_id],
    ).fetchone()


def find_payment(db: Connection[DictRow], org_id: str, order_id: str) -> dict[str, Any] | None:
    return db.execute(
        "SELECT org_id, order_id, payment_id, status, status_reason, updated_at"
        " FROM payments WHERE org_id = %s AND order_id = %s",
        [org_id, order_id],
    ).fetchone()


def find_events(db: Connection[DictRow], org_id: str, order_id: str) -> list[dict[str, Any]]:
    return db.execute(
        "SELECT org_id, order_id, event_id, type, occurred_at, recorded_at, location,"
        " proof_of_delivery_ref FROM delivery_events WHERE org_id = %s AND order_id = %s"
        " ORDER BY occurred_at, event_id",
        [org_id, order_id],
    ).fetchall()

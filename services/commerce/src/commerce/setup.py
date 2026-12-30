"""Create the tables and load the fictional records. Running it again changes nothing."""

from datetime import date
from importlib.resources import files
from typing import Any

import psycopg

from commerce.config import OwnerSettings
from commerce.seed_data import GRANTS, SEED_ORDERS, seed_time
from commerce.store import SCHEMA_VERSION

COLUMNS = {
    "client_organizations": "client_id, org_id",
    "orders": "org_id, order_id, placed_at, promised_delivery_date, fulfilment_status, updated_at",
    "payments": "org_id, payment_id, order_id, status, status_reason, updated_at",
    "delivery_events": "org_id, event_id, order_id, type, occurred_at, recorded_at, location,"
    " proof_of_delivery_ref",
}


def add_rows(db: psycopg.Connection[Any], table: str, rows: list[tuple[Any, ...]]) -> int:
    """Existing rows are kept. Returns how many are new. The names come from this file only."""
    places = ", ".join(["%s"] * len(COLUMNS[table].split(",")))
    statement = f"INSERT INTO {table} ({COLUMNS[table]}) VALUES ({places}) ON CONFLICT DO NOTHING"  # noqa: S608
    with db.cursor() as cursor:
        cursor.executemany(statement.encode(), rows)
        return cursor.rowcount


def seed_rows() -> dict[str, list[tuple[Any, ...]]]:
    return {
        "client_organizations": list(GRANTS),
        "orders": [
            (
                o.org_id,
                o.order_id,
                seed_time(o.placed_at),
                date.fromisoformat(o.promised),
                o.status,
                seed_time(o.events[-1][0] if o.events else o.placed_at),
            )
            for o in SEED_ORDERS
        ],
        "payments": [
            (
                o.org_id,
                f"pay_{o.number}",
                o.order_id,
                o.payment,
                o.payment_reason,
                seed_time(o.placed_at),
            )
            for o in SEED_ORDERS
        ],
        "delivery_events": [
            (
                o.org_id,
                f"dev_{o.number}_{position}",
                o.order_id,
                kind,
                seed_time(when),
                seed_time(when),
                location,
                None,
            )
            for o in SEED_ORDERS
            for position, (when, kind, location) in enumerate(o.events, start=1)
        ],
    }


def create_tables(db: psycopg.Connection[Any]) -> None:
    exists = db.execute("SELECT to_regclass('schema_versions')").fetchone()
    if exists == (None,):
        db.execute((files("commerce") / "schema.sql").read_bytes())
    row = db.execute("SELECT max(version) FROM schema_versions").fetchone()
    if row != (SCHEMA_VERSION,):
        raise SystemExit(f"The commerce database has version {row}, not {SCHEMA_VERSION}.")


def main() -> None:
    url = OwnerSettings().owner_database_url.get_secret_value()
    with psycopg.connect(url) as db:
        db.execute("SELECT pg_advisory_xact_lock(1)")
        create_tables(db)
        for table, rows in seed_rows().items():
            add_rows(db, table, rows)
    print("The commerce records are ready.")


if __name__ == "__main__":
    main()

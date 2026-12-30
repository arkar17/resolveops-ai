"""One time only: copy the records that ResolveOps kept before it used this service.

ResolveOps moved its old tables to the schema "retired_commerce" and can no longer read them. This
copies every row that is missing here, and then compares all of them. It changes and deletes nothing
in ResolveOps. If a row differs, nothing is copied. Running it again is safe.
"""

from typing import Any

import psycopg
from psycopg.rows import tuple_row
from pydantic import SecretStr

from commerce.config import CONFIG, OwnerSettings
from commerce.setup import COLUMNS, add_rows

OLD_TABLES = {
    "orders": "business_orders",
    "payments": "business_payments",
    "delivery_events": "business_delivery_events",
}


class SourceSettings(OwnerSettings):
    model_config = CONFIG

    # The database of ResolveOps, as its owner. Used here only, to read.
    source_database_url: SecretStr


def copy(source: psycopg.Connection[Any], target: psycopg.Connection[Any]) -> dict[str, int]:
    """Returns the number of rows in each old table. The names come from this file only."""
    counts = {}
    for table, old in OLD_TABLES.items():
        columns = COLUMNS[table]
        rows = source.execute(
            f"SELECT {columns} FROM retired_commerce.{old}".encode()  # noqa: S608
        ).fetchall()
        add_rows(target, table, rows)
        here = set(target.execute(f"SELECT {columns} FROM {table}".encode()).fetchall())  # noqa: S608
        different = [row[:2] for row in rows if row not in here]
        if different:
            raise SystemExit(f"Nothing was copied. These {table} differ: {different[:5]}")
        counts[table] = len(rows)
    return counts


def main() -> None:
    settings = SourceSettings()
    source_url = settings.source_database_url.get_secret_value()
    target_url = settings.owner_database_url.get_secret_value()
    with (
        psycopg.connect(source_url, row_factory=tuple_row) as source,
        psycopg.connect(target_url) as target,
    ):
        source.read_only = True
        counts = copy(source, target)
    print(f"Every old record is in the commerce database: {counts}")


if __name__ == "__main__":
    main()

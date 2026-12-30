"""Creating the records, and moving the old ones from the database of ResolveOps."""

from collections.abc import Callable, Iterator
from typing import Any

import psycopg
import pytest

from commerce.move_records import copy
from commerce.setup import COLUMNS
from conftest import fill, owner_url

type Db = psycopg.Connection[Any]
MOVED = ("orders", "payments", "delivery_events")


def rows(db: Db) -> dict[str, list[Any]]:
    return {
        t: db.execute(f"SELECT {COLUMNS[t]} FROM {t} ORDER BY 1, 2".encode()).fetchall()
        for t in MOVED
    }


@pytest.fixture
def databases(make_database: Callable[[], str]) -> Iterator[tuple[Db, Db]]:
    """The old tables with the sample records, and the new database with the same ones."""
    old, new = make_database(), make_database()
    fill(old)
    fill(new)
    with psycopg.connect(owner_url(old)) as source, psycopg.connect(owner_url(new)) as target:
        source.execute("CREATE SCHEMA retired_commerce")
        for table in MOVED:
            source.execute(f"ALTER TABLE {table} RENAME TO business_{table}".encode())
            source.execute(f"ALTER TABLE business_{table} SET SCHEMA retired_commerce".encode())
        source.commit()
        yield source, target


def test_the_setup_can_be_repeated_and_keeps_changes(make_database: Callable[[], str]) -> None:
    name = make_database()
    fill(name)
    with psycopg.connect(owner_url(name), autocommit=True) as db:
        db.execute("UPDATE orders SET fulfilment_status = 'delivered' WHERE order_id = 'NS-1001'")
        before = rows(db)
        assert [len(before[t]) for t in MOVED] == [8, 8, 15]
        fill(name)
        assert rows(db) == before


def test_missing_records_are_copied_and_the_old_ones_stay(databases: tuple[Db, Db]) -> None:
    source, target = databases
    source.execute(
        "INSERT INTO retired_commerce.business_orders VALUES"
        " ('org_northstar', 'NS-7', now(), '2026-01-05', 'released', now())"
    )
    before = source.execute("SELECT * FROM retired_commerce.business_orders").fetchall()
    assert copy(source, target) == {"orders": 9, "payments": 8, "delivery_events": 15}
    assert copy(source, target) == {"orders": 9, "payments": 8, "delivery_events": 15}
    assert len(rows(target)["orders"]) == 9
    assert source.execute("SELECT * FROM retired_commerce.business_orders").fetchall() == before


def test_a_record_that_differs_stops_the_copy(databases: tuple[Db, Db]) -> None:
    source, target = databases
    before = rows(target)
    source.execute(
        "INSERT INTO retired_commerce.business_orders VALUES"
        " ('org_northstar', 'NS-7', now(), '2026-01-05', 'released', now())"
    )
    source.execute(
        "UPDATE retired_commerce.business_payments SET status = 'failed' WHERE order_id = 'NS-1001'"
    )
    target.commit()
    with pytest.raises(SystemExit, match="pay_1001"), target.transaction():
        copy(source, target)
    assert rows(target) == before

from collections.abc import Callable

import psycopg
import pytest
from alembic import command
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient

from conftest import alembic_config, app_url, owner_url, prepare, settings_for
from resolveops_api.auth import SESSION_COOKIE
from resolveops_api.main import create_app
from resolveops_api.routes.health import REQUIRED_REVISION
from resolveops_api.seed import seed
from resolveops_api.seed_data import SEED_POLICIES

TABLES = (
    "organizations",
    "users",
    "memberships",
    "cases",
    "audit_events",
    "policy_documents",
    "policy_versions",
    "policy_passages",
)


def snapshot(name: str) -> dict[str, list[tuple[object, ...]]]:
    with psycopg.connect(owner_url(name).replace("+psycopg", "")) as db:
        return {t: db.execute(f"SELECT * FROM {t} ORDER BY 1, 2").fetchall() for t in TABLES}


def test_migrations_and_seed_can_be_repeated(make_database: Callable[[], str]) -> None:
    name = make_database()
    config = alembic_config(name)
    command.upgrade(config, "head")
    seed(owner_url(name))
    first = snapshot(name)
    assert all(first.values())

    with psycopg.connect(owner_url(name).replace("+psycopg", "")) as db:
        db.execute(
            "UPDATE cases SET status = 'closed', closed_by = 'usr_agent_01', closed_at = now(),"
            " close_reason = 'Done' WHERE case_id = 'case_0001'"
        )
        # Seeding again must not bring back a policy that an admin withdrew.
        db.execute(
            "UPDATE policy_versions SET status = 'withdrawn', withdrawn_at = now()"
            " WHERE policy_id = 'POL-HOLD'"
        )
    edited = snapshot(name)

    command.upgrade(config, "head")
    seed(owner_url(name))
    assert snapshot(name) == edited, "seeding must not overwrite existing work"

    command.downgrade(config, "base")
    command.upgrade(config, "head")
    seed(owner_url(name))
    assert snapshot(name) == first


def test_later_policy_versions_reach_an_existing_database(
    make_database: Callable[[], str],
) -> None:
    """But never over something that a person withdrew or uploaded."""
    query = (
        "SELECT policy_id, version, status, effective_to IS NULL, rule_parameters IS NOT NULL"
        " FROM policy_versions WHERE org_id = 'org_northstar'"
        " AND policy_id IN ('POL-DELAY', 'POL-HOLD') ORDER BY 1, 2"
    )
    untouched, changed = make_database(), make_database()
    for name in (untouched, changed):
        prepare(name, SEED_POLICIES)
    with psycopg.connect(owner_url(changed).replace("+psycopg", "")) as db:
        db.execute("UPDATE policy_versions SET status = 'withdrawn' WHERE policy_id = 'POL-HOLD'")
        db.execute(
            "UPDATE policy_versions SET uploaded_by = 'usr_admin_01'"
            " WHERE policy_id = 'POL-DELAY' AND version = 2 AND org_id = 'org_northstar'"
        )
    found = {}
    for name in (untouched, changed):
        seed(owner_url(name))
        with psycopg.connect(owner_url(name).replace("+psycopg", "")) as db:
            found[name] = db.execute(query).fetchall()
    assert found[untouched] == [
        ("POL-DELAY", 1, "published", False, True),
        ("POL-DELAY", 2, "published", False, True),
        ("POL-DELAY", 3, "published", True, True),
        ("POL-HOLD", 1, "published", False, True),
        ("POL-HOLD", 2, "published", True, True),
    ]
    assert [row[:3] for row in found[changed]] == [
        ("POL-DELAY", 1, "published"),
        ("POL-DELAY", 2, "published"),
        ("POL-HOLD", 1, "withdrawn"),
    ]


def test_models_match_migrations(database: str) -> None:
    command.check(alembic_config(database))


def test_readiness_needs_a_reachable_and_migrated_database(
    database: str, make_database: Callable[[], str]
) -> None:
    head = ScriptDirectory.from_config(alembic_config(database)).get_current_head()
    assert head == REQUIRED_REVISION
    expected = {database: 200, make_database(): 503, "does_not_exist": 503}
    for name, status in expected.items():
        with TestClient(create_app(settings_for(name))) as client:
            assert client.get("/health/live").status_code == 200
            assert client.get("/health/ready").status_code == status


def test_database_errors_are_reported_without_details(
    caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    cookies = {SESSION_COOKIE: "any"}
    with TestClient(create_app(settings_for("does_not_exist")), cookies=cookies) as client:
        response = client.get("/api/me")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "service_unavailable"
    output = response.text + caplog.text + capsys.readouterr().out
    assert "database_error" in output
    assert "does_not_exist" not in output


def test_g1_data_survives_the_upgrade(make_database: Callable[[], str]) -> None:
    """Seeded and user-created cases from G1 are kept, and audit events are not rewritten."""
    name = make_database()
    command.upgrade(alembic_config(name), "0001")
    with psycopg.connect(owner_url(name).replace("+psycopg", ""), autocommit=True) as db:
        db.execute("INSERT INTO organizations VALUES ('org_northstar', 'N', 'Asia/Singapore')")
        db.execute("INSERT INTO users VALUES ('usr_agent_01', 'Avery Lin')")
        db.execute(
            "INSERT INTO memberships VALUES ('org_northstar', 'usr_agent_01', 'support_agent')"
        )
        for case_id, actor_type, actor in (
            ("case_0001", "system", "seed"),
            ("case_mine", "user", "usr_agent_01"),
        ):
            db.execute(
                "INSERT INTO cases VALUES (%s, 'org_northstar', 'NS-1001', 'delivery_delay',"
                " 'open', 'Where?', 'usr_agent_01', now())",
                [case_id],
            )
            db.execute(
                "INSERT INTO audit_events VALUES (%s, 'org_northstar', now(), %s, %s, NULL,"
                " 'case.created', %s, 'case', %s, NULL, '{}')",
                [f"aud_{case_id}", actor_type, actor, case_id, case_id],
            )
        events = db.execute("SELECT * FROM audit_events ORDER BY 1").fetchall()

        prepare(name)

        cases = "SELECT case_id, created_by, assigned_to, customer_question FROM cases"
        assert db.execute(f"{cases} WHERE customer_question = 'Where?' ORDER BY 1").fetchall() == [
            ("case_0001", None, "usr_agent_01", "Where?"),
            ("case_mine", "usr_agent_01", "usr_agent_01", "Where?"),
        ]
        kept = "SELECT * FROM audit_events WHERE event_id = ANY(%s) ORDER BY 1"
        assert db.execute(kept, [[e[0] for e in events]]).fetchall() == events


OLD_TABLES = ("business_orders", "business_payments", "business_delivery_events")


def test_old_commerce_records_are_kept_but_the_api_cannot_read_them(
    make_database: Callable[[], str],
) -> None:
    name = make_database()
    config = alembic_config(name)
    command.upgrade(config, "0010")
    with psycopg.connect(owner_url(name).replace("+psycopg", ""), autocommit=True) as db:
        db.execute("INSERT INTO organizations VALUES ('org_x', 'X', 'UTC')")
        db.execute("INSERT INTO business_orders VALUES ('org_x', 'X-1', now(), now(), 'a', now())")
        before = db.execute("SELECT * FROM business_orders").fetchall()
        command.upgrade(config, "head")
        assert db.execute("SELECT * FROM retired_commerce.business_orders").fetchall() == before
        with psycopg.connect(app_url(name).replace("+psycopg", ""), autocommit=True) as app:
            for table in OLD_TABLES:
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    app.execute(f"SELECT * FROM retired_commerce.{table}")
        command.downgrade(config, "0010")
        assert db.execute("SELECT * FROM business_orders").fetchall() == before

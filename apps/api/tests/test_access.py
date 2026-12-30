import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from conftest import ORIGIN, SignIn, app_url, owner_url, settings_for
from resolveops_api.main import create_app

NEW_CASE = {"order_id": "NS-1001", "customer_question": "Where is my order?"}


@pytest.mark.parametrize(
    ("user_id", "can_create", "can_view_all_audit"),
    [
        ("usr_agent_01", True, False),
        ("usr_reviewer_01", False, False),
        ("usr_admin_01", False, True),
    ],
)
def test_role_permissions(
    sign_in: SignIn, user_id: str, can_create: bool, can_view_all_audit: bool
) -> None:
    client = sign_in(user_id)
    assert client.get("/api/cases").status_code == 200
    assert client.get("/api/cases/case_0001").status_code == 200
    assert client.get("/api/cases/case_0001/audit-events").status_code == 200
    assert client.post("/api/cases", json=NEW_CASE).status_code == (201 if can_create else 403)
    assert client.get("/api/audit-events").status_code == (200 if can_view_all_audit else 403)


def test_lists_contain_only_the_users_organization(sign_in: SignIn) -> None:
    northstar = sign_in("usr_admin_01")
    harborlight = sign_in("usr_hl_admin_01")
    for path in ("/api/cases", "/api/audit-events"):
        ours = northstar.get(path).json()["items"]
        theirs = harborlight.get(path).json()["items"]
        assert ours and {item["org_id"] for item in ours} == {"org_northstar"}
        assert theirs and {item["org_id"] for item in theirs} == {"org_harborlight"}


@pytest.mark.parametrize("suffix", ["", "/audit-events"])
@pytest.mark.parametrize(
    ("user_id", "foreign_case"),
    [("usr_hl_agent_01", "case_0001"), ("usr_admin_01", "case_hl_0001")],
)
def test_foreign_case_looks_the_same_as_a_missing_case(
    sign_in: SignIn, user_id: str, foreign_case: str, suffix: str
) -> None:
    client = sign_in(user_id)
    foreign = client.get(f"/api/cases/{foreign_case}{suffix}")
    missing = client.get(f"/api/cases/case_does_not_exist{suffix}")
    assert foreign.status_code == missing.status_code == 404
    for response in (foreign, missing):
        body = response.json()["error"]
        assert (body["code"], body["message"]) == ("not_found", "Not found.")


def test_forged_organization_and_role_have_no_effect(sign_in: SignIn) -> None:
    client = sign_in("usr_hl_agent_01")
    headers = {"X-Org-ID": "org_northstar", "X-Role": "admin"}
    listed = client.get("/api/cases?org_id=org_northstar", headers=headers).json()["items"]
    assert {item["org_id"] for item in listed} == {"org_harborlight"}
    assert client.get("/api/audit-events?role=admin", headers=headers).status_code == 403
    forged = client.post("/api/cases", json={**NEW_CASE, "org_id": "org_northstar"})
    assert forged.status_code == 422


def test_api_filters_hold_without_row_level_security(database: str) -> None:
    """The schema owner bypasses the policies, so only the API's own filters apply here."""
    settings = settings_for(database, database_url=SecretStr(owner_url(database)))
    with TestClient(create_app(settings), headers={"Origin": ORIGIN}) as client:
        client.post("/api/dev-auth/sign-in", json={"user_id": "usr_hl_admin_01"})
        for path in ("/api/cases", "/api/audit-events"):
            items = client.get(path).json()["items"]
            assert items and {item["org_id"] for item in items} == {"org_harborlight"}
        for path in ("/api/cases/case_0001", "/api/cases/case_0001/audit-events"):
            assert client.get(path).status_code == 404


def test_database_blocks_cross_organization_access_without_api_filters(database: str) -> None:
    """Row-level security must hold even if a query forgets its organization filter."""
    dsn = app_url(database).replace("+psycopg", "")
    with psycopg.connect(dsn) as app:
        for table in ("organizations", "memberships", "users", "cases", "audit_events"):
            assert app.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,), table

        app.execute("SELECT set_config('app.org_id', 'org_harborlight', true)")
        orgs = app.execute("SELECT DISTINCT org_id FROM cases").fetchall()
        assert orgs == [("org_harborlight",)]
        users = app.execute("SELECT user_id FROM users ORDER BY 1").fetchall()
        assert users == [("usr_hl_admin_01",), ("usr_hl_agent_01",)]

        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            app.execute(
                "INSERT INTO cases VALUES ('case_x', 'org_northstar', 'NS-1', 'delivery_delay',"
                " 'open', 'q', 'usr_agent_01', now())"
            )

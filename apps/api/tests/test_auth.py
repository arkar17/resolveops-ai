import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from conftest import ORIGIN, SignIn, settings_for
from resolveops_api.auth import SESSION_COOKIE
from resolveops_api.main import create_app


def test_api_refuses_to_start_with_dev_sign_in_outside_development(database: str) -> None:
    with pytest.raises(ValidationError, match="requires RESOLVEOPS_ENV=development") as error:
        settings_for(database, env="production", commerce_url=None)
    assert "local-app" not in str(error.value), "the database password must not be printed"


def test_dev_sign_in_is_off_unless_configured(
    database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With only a database URL set, the API must come up locked."""
    for name in ("RESOLVEOPS_ENV", "RESOLVEOPS_DEV_AUTH_ENABLED"):
        monkeypatch.delenv(name, raising=False)
    url = settings_for(database).database_url.get_secret_value()
    monkeypatch.setenv("RESOLVEOPS_DATABASE_URL", url)
    with TestClient(create_app(), headers={"Origin": ORIGIN}) as client:
        assert client.get("/api/dev-auth/accounts").status_code == 404
        body = {"user_id": "usr_admin_01"}
        assert client.post("/api/dev-auth/sign-in", json=body).status_code == 404
        assert client.get("/openapi.json").status_code == 404


def test_turning_dev_sign_in_off_ends_existing_dev_sessions(database: str, sign_in: SignIn) -> None:
    token = sign_in("usr_admin_01").cookies[SESSION_COOKIE]
    locked = create_app(
        settings_for(database, env="production", commerce_url=None, dev_auth_enabled=False)
    )
    with TestClient(locked, cookies={SESSION_COOKIE: token}) as client:
        assert client.get("/api/me").status_code == 401


def test_session_cookie_is_protected_and_only_its_hash_is_stored(
    database: str, owner: psycopg.Connection
) -> None:
    with TestClient(create_app(settings_for(database)), headers={"Origin": ORIGIN}) as client:
        response = client.post("/api/dev-auth/sign-in", json={"user_id": "usr_agent_01"})
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    token = response.cookies[SESSION_COOKIE]
    stored = owner.execute("SELECT token_hash FROM sessions").fetchall()
    assert stored and token not in {row[0] for row in stored}


def test_sign_in_accepts_only_listed_accounts_and_no_extra_claims(sign_in: SignIn) -> None:
    client = sign_in("usr_agent_01")
    unknown = client.post("/api/dev-auth/sign-in", json={"user_id": "usr_unknown"})
    assert unknown.status_code == 404
    forged = client.post("/api/dev-auth/sign-in", json={"user_id": "usr_agent_01", "role": "admin"})
    assert forged.status_code == 422


@pytest.mark.parametrize("cookie", [None, "not-a-real-token"])
def test_protected_routes_need_a_valid_session(database: str, cookie: str | None) -> None:
    cookies = {SESSION_COOKIE: cookie} if cookie else {}
    with TestClient(create_app(settings_for(database)), cookies=cookies) as client:
        for path in ("/api/me", "/api/cases", "/api/cases/case_0001", "/api/audit-events"):
            response = client.get(path)
            assert response.status_code == 401
            assert response.json()["error"]["code"] == "not_authenticated"


def test_sign_out_and_expiry_end_the_session_on_the_server(
    sign_in: SignIn, owner: psycopg.Connection
) -> None:
    client = sign_in("usr_agent_01")
    token = client.cookies[SESSION_COOKIE]
    assert client.post("/api/sign-out").status_code == 204
    client.cookies.set(SESSION_COOKIE, token)  # Replay the old cookie.
    assert client.get("/api/me").status_code == 401

    expired = sign_in("usr_reviewer_01")
    owner.execute("UPDATE sessions SET expires_at = now() WHERE user_id = 'usr_reviewer_01'")
    assert expired.get("/api/me").status_code == 401


@pytest.mark.parametrize("origin", ["https://attacker.example", "null", None])
def test_cross_site_writes_are_blocked(sign_in: SignIn, origin: str | None) -> None:
    client = sign_in("usr_agent_01")
    before = client.get("/api/cases").json()["total"]
    del client.headers["Origin"]
    response = client.post(
        "/api/cases",
        json={"order_id": "NS-1001", "customer_question": "Where is it?"},
        headers={"Origin": origin} if origin else {},
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "origin_not_allowed"
    assert client.get("/api/cases").json()["total"] == before


def test_role_changes_apply_to_existing_sessions(
    sign_in: SignIn, owner: psycopg.Connection
) -> None:
    client = sign_in("usr_reviewer_01")
    change = "UPDATE memberships SET role = %s WHERE user_id = 'usr_reviewer_01'"
    owner.execute(change, ["support_agent"])
    try:
        assert client.get("/api/me").json()["role"] == "support_agent"
    finally:
        owner.execute(change, ["reviewer"])

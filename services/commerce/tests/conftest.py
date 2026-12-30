import os
import secrets
import time
from collections.abc import Callable, Iterator
from typing import Any

import jwt
import psycopg
import pytest
from pydantic import SecretStr
from starlette.testclient import TestClient

from commerce.config import Settings
from commerce.server import create_app
from commerce.setup import add_rows, create_tables, seed_rows

PORT = os.environ.get("TEST_DB_PORT", "55439")
SECRET = "only-for-tests-0123456789-0123456789"
ADMIN = f"postgresql://postgres:local-superuser@127.0.0.1:{PORT}/postgres"


def owner_url(name: str) -> str:
    return f"postgresql://commerce_owner:local-commerce-owner@127.0.0.1:{PORT}/{name}"


def app_url(name: str) -> str:
    return f"postgresql://commerce_app:local-commerce-app@127.0.0.1:{PORT}/{name}"


def fill(name: str) -> None:
    with psycopg.connect(owner_url(name)) as db:
        create_tables(db)
        for table, rows in seed_rows().items():
            add_rows(db, table, rows)


@pytest.fixture(scope="session")
def make_database() -> Iterator[Callable[[], str]]:
    created: list[str] = []
    with psycopg.connect(ADMIN, autocommit=True) as admin:

        def make() -> str:
            name = f"commerce_{secrets.token_hex(6)}"
            admin.execute(f'CREATE DATABASE "{name}" OWNER commerce_owner')
            created.append(name)
            return name

        yield make
        for name in created:
            admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')


@pytest.fixture(scope="session")
def database(make_database: Callable[[], str]) -> str:
    name = make_database()
    fill(name)
    return name


@pytest.fixture
def owner(database: str) -> Iterator[psycopg.Connection[Any]]:
    with psycopg.connect(owner_url(database), autocommit=True) as db:
        yield db


@pytest.fixture(scope="session")
def service(database: str) -> Iterator[TestClient]:
    settings = Settings(
        database_url=SecretStr(app_url(database)),
        client_secret=SecretStr(SECRET),
        allowed_hosts="testserver",
    )
    with TestClient(create_app(settings), raise_server_exceptions=False) as client:
        yield client


def token(secret: str = SECRET, algorithm: str = "HS256", **changes: Any) -> str:
    """A valid token, apart from the changes. A change to None removes the claim."""
    now = int(time.time())
    claims = {
        "iss": "resolveops-api",
        "aud": "resolveops-commerce",
        "scope": "commerce:read",
        "org_id": "org_northstar",
        "iat": now,
        "exp": now + 60,
    } | changes
    present = {name: value for name, value in claims.items() if value is not None}
    return jwt.encode(present, secret, algorithm=algorithm)


def rpc(client: TestClient, bearer: str | None, method: str, **params: Any) -> Any:
    """One MCP request over HTTP, written out, so that these tests do not depend on a client."""
    version = "2026-07-28"
    headers = {
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": version,
        "Mcp-Method": method,
    }
    if "name" in params:
        headers["Mcp-Name"] = params["name"]
    if bearer is not None:
        headers["Authorization"] = f"Bearer {bearer}"
    meta = {
        "io.modelcontextprotocol/protocolVersion": version,
        "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "1"},
        "io.modelcontextprotocol/clientCapabilities": {},
    }
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params | {"_meta": meta}}
    return client.post("/mcp", json=body, headers=headers)


def call(client: TestClient, tool: str, bearer: str | None = None, **arguments: Any) -> Any:
    response = rpc(client, bearer or token(), "tools/call", name=tool, arguments=arguments)
    assert response.status_code == 200, response.text
    return response.json()["result"]

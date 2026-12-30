import os
import secrets
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import SecretStr

from commerce_service import SECRET, commerce
from resolveops_api.config import Settings
from resolveops_api.main import create_app
from resolveops_api.seed import seed
from resolveops_api.seed_data import NEW_POLICY_VERSIONS, SEED_POLICIES, SeedPolicy

PORT = os.environ.get("TEST_DB_PORT", "55439")
ORIGIN = "http://localhost:3000"
ALL_POLICIES = SEED_POLICIES + NEW_POLICY_VERSIONS
API_ROOT = Path(__file__).parents[1]


def url(role: str, password: str, database: str) -> str:
    return f"postgresql+psycopg://{role}:{password}@127.0.0.1:{PORT}/{database}"


def owner_url(database: str) -> str:
    return url("resolveops_owner", "local-owner", database)


def app_url(database: str) -> str:
    return url("resolveops_app", "local-app", database)


def alembic_config(database: str) -> Config:
    config = Config(API_ROOT / "alembic.ini")
    config.attributes["url"] = owner_url(database)
    return config


def prepare(name: str, policies: Sequence[SeedPolicy] = ALL_POLICIES) -> str:
    command.upgrade(alembic_config(name), "head")
    seed(owner_url(name), policies)
    return name


@pytest.fixture(scope="session")
def make_database() -> Iterator[Callable[[], str]]:
    """Create empty databases on the throwaway test server."""
    created: list[str] = []
    with psycopg.connect(
        f"postgresql://postgres:local-superuser@127.0.0.1:{PORT}/postgres", autocommit=True
    ) as admin:

        def make() -> str:
            name = f"test_{secrets.token_hex(6)}"
            admin.execute(f'CREATE DATABASE "{name}" OWNER resolveops_owner')
            created.append(name)
            return name

        yield make
        for name in created:
            admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')


@pytest.fixture(scope="session")
def database(make_database: Callable[[], str]) -> str:
    return prepare(make_database())


@pytest.fixture
def owner(database: str) -> Iterator[psycopg.Connection]:
    """Direct access as the schema owner, for arranging and checking state."""
    dsn = owner_url(database).replace("+psycopg", "")
    with psycopg.connect(dsn, autocommit=True) as connection:
        yield connection


def settings_for(database: str, **changes: object) -> Settings:
    values: dict[str, object] = {
        "env": "development",
        "dev_auth_enabled": True,
        "database_url": SecretStr(app_url(database)),
        "commerce_url": commerce().url,
        "commerce_secret": SecretStr(SECRET),
        # Long, because many tests share this computer. Outages have their own tests.
        "commerce_timeout_seconds": 10,
    }
    return Settings(**(values | changes))  # type: ignore[arg-type]


SignIn = Callable[[str], TestClient]


@pytest.fixture
def sign_in(database: str) -> Iterator[SignIn]:
    clients: list[TestClient] = []
    app = create_app(settings_for(database))

    def _sign_in(user_id: str) -> TestClient:
        client = TestClient(app, headers={"Origin": ORIGIN}, raise_server_exceptions=False)
        response = client.post("/api/dev-auth/sign-in", json={"user_id": user_id})
        assert response.status_code == 200, response.text
        clients.append(client)
        return client

    yield _sign_in
    for client in clients:
        client.close()
    app.state.database.engine.dispose()

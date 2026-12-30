"""The real commerce service for the API tests, in its own process with its own environment.

It starts once for each test process, when the first application needs it. It has its own database
on the throwaway test server.
"""

import atexit
import os
import secrets
import socket
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import psycopg

PROJECT = Path(__file__).parents[3] / "services" / "commerce"
PORT = os.environ.get("TEST_DB_PORT", "55439")
SECRET = "only-for-tests-0123456789-0123456789"  # noqa: S105
ADMIN = f"postgresql://postgres:local-superuser@127.0.0.1:{PORT}/postgres"


@dataclass(frozen=True)
class Commerce:
    url: str
    # As the owner of the commerce tables, for arranging records.
    db: psycopg.Connection


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
        return port


@cache
def commerce() -> Commerce:
    name = f"commerce_{secrets.token_hex(6)}"
    admin = psycopg.connect(ADMIN, autocommit=True)
    admin.execute(f'CREATE DATABASE "{name}" OWNER commerce_owner')
    address = f"127.0.0.1:{PORT}/{name}"
    owner = f"postgresql://commerce_owner:local-commerce-owner@{address}"
    environment = {
        "PATH": os.environ["PATH"],
        "HOME": os.environ.get("HOME", ""),
        "COMMERCE_OWNER_DATABASE_URL": owner,
        "COMMERCE_DATABASE_URL": f"postgresql://commerce_app:local-commerce-app@{address}",
        "COMMERCE_CLIENT_SECRET": SECRET,
    }
    # uv uses the locked environment of the service, not the one of the API.
    run = ["uv", "run", "--locked", "--quiet", "--project", str(PROJECT)]
    subprocess.run([*run, "python", "-m", "commerce.setup"], env=environment, check=True)  # noqa: S603
    python = PROJECT / ".venv" / "bin" / "python"
    port = free_port()
    server = subprocess.Popen(  # noqa: S603
        [python, "-m", "uvicorn", "--factory", "commerce.server:create_app", "--port", str(port)],
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    db = psycopg.connect(owner, autocommit=True)

    @atexit.register
    def stop() -> None:
        server.terminate()
        server.wait(10)
        db.close()
        admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
        admin.close()

    deadline = time.monotonic() + 20
    while True:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=2):  # noqa: S310
                return Commerce(f"http://127.0.0.1:{port}/mcp", db)
        except urllib.error.URLError, ConnectionError:
            if time.monotonic() > deadline or server.poll() is not None:
                raise
            time.sleep(0.05)

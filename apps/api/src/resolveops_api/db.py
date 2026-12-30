from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker


class Database:
    def __init__(self, url: str) -> None:
        self.engine = create_engine(url, pool_pre_ping=True, connect_args={"connect_timeout": 5})
        self._sessions = sessionmaker(self.engine, expire_on_commit=False)

    @contextmanager
    def transaction(
        self,
        *,
        org_id: str | None = None,
        user_id: str | None = None,
        role: str | None = None,
    ) -> Iterator[Session]:
        """Open one transaction, limited to the given organization, user and role.

        The settings feed the row-level security policies. They are transaction-local,
        so they cannot leak to the next request that reuses the pooled connection.
        """
        with self._sessions.begin() as session:
            if org_id is not None:
                set_local(session, "app.org_id", org_id)
            if user_id is not None:
                set_local(session, "app.user_id", user_id)
            if role is not None:
                set_local(session, "app.role", role)
            yield session


def set_local(session: Session, name: str, value: str) -> None:
    session.execute(select(func.set_config(name, value, True)))

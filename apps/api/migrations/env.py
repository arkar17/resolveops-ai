"""Alembic runs as the schema owner, never as the API's restricted role."""

from alembic import context
from sqlalchemy import create_engine

from resolveops_api.config import OwnerSettings
from resolveops_api.models import Base

if context.is_offline_mode():
    raise SystemExit("Offline migrations are not supported.")

url = context.config.attributes.get("url") or OwnerSettings().owner_database_url.get_secret_value()
engine = create_engine(url)
with engine.connect() as connection:
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()
engine.dispose()

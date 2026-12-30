"""Orders, payments and delivery events now belong to the commerce service.

The old tables are not deleted. They move to a schema that the API's role cannot use, so that
"python -m commerce.move_records" can copy and compare them. Deleting them is a later decision.

Revision ID: 0011
Revises: 0010
"""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

APP = "resolveops_app"
TABLES = ("business_orders", "business_payments", "business_delivery_events")


def upgrade() -> None:
    op.execute("CREATE SCHEMA retired_commerce")
    for table in TABLES:
        op.execute(f"REVOKE ALL ON {table} FROM {APP}")
        op.execute(f"ALTER TABLE {table} SET SCHEMA retired_commerce")


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"ALTER TABLE retired_commerce.{table} SET SCHEMA public")
        op.execute(f"GRANT SELECT ON {table} TO {APP}")
    op.execute("DROP SCHEMA retired_commerce")

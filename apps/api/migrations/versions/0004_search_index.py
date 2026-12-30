"""What the Qdrant search index holds, as last written by the indexer.

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

APP = "resolveops_app"
TIMESTAMP = sa.DateTime(timezone=True)
ORG = "org_id = current_setting('app.org_id', true)"
ROLE = "current_setting('app.role', true)"
TABLE = "policy_index_versions"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("org_id", sa.Text, primary_key=True),
        sa.Column("policy_id", sa.Text, primary_key=True),
        sa.Column("version", sa.Integer, primary_key=True),
        sa.Column("index_name", sa.Text, primary_key=True),
        sa.Column("status", sa.Text, nullable=False),
        # The dates as the index has them. They can briefly differ from policy_versions.
        sa.Column("effective_from", TIMESTAMP, nullable=False),
        sa.Column("effective_to", TIMESTAMP),
        sa.Column("passages", sa.Integer, nullable=False),
        sa.Column("truncated_passages", sa.Integer, nullable=False),
        sa.Column("embedding_model", sa.Text, nullable=False),
        sa.Column("dimensions", sa.Integer, nullable=False),
        sa.Column("chunker", sa.Text, nullable=False),
        sa.Column("updated_at", TIMESTAMP, nullable=False),
        sa.ForeignKeyConstraint(
            ["org_id", "policy_id", "version"],
            ["policy_versions.org_id", "policy_versions.policy_id", "policy_versions.version"],
            name="fk_policy_index_versions_version",
        ),
        sa.CheckConstraint(
            "status IN ('writing', 'ready')", name="ck_policy_index_versions_status"
        ),
    )
    op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
    # A user sees the index state only of versions that they may read.
    op.execute(
        f"CREATE POLICY {TABLE}_read ON {TABLE} FOR SELECT TO {APP} USING ({ORG} AND EXISTS ("
        f"SELECT 1 FROM policy_versions v WHERE v.org_id = {TABLE}.org_id"
        f" AND v.policy_id = {TABLE}.policy_id AND v.version = {TABLE}.version))"
    )
    # The indexer works for one organization at a time, with the admin setting.
    writer = f"{ORG} AND {ROLE} = 'admin'"
    op.execute(f"CREATE POLICY {TABLE}_add ON {TABLE} FOR INSERT TO {APP} WITH CHECK ({writer})")
    op.execute(f"CREATE POLICY {TABLE}_change ON {TABLE} FOR UPDATE TO {APP} USING ({writer})")
    op.execute(f"CREATE POLICY {TABLE}_remove ON {TABLE} FOR DELETE TO {APP} USING ({writer})")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {TABLE} TO {APP}")
    # The indexer must know which organizations exist. No user has this role.
    op.execute(
        f"CREATE POLICY organizations_index ON organizations FOR SELECT TO {APP}"
        f" USING ({ROLE} = 'indexer')"
    )


def downgrade() -> None:
    op.execute("DROP POLICY organizations_index ON organizations")
    op.drop_table(TABLE)

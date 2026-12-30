"""Policy documents, immutable versions and searchable passages.

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import TSVECTOR

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

APP = "resolveops_app"
TIMESTAMP = sa.DateTime(timezone=True)
ORG = "org_id = current_setting('app.org_id', true)"
ROLE = "current_setting('app.role', true)"
IS_ADMIN = f"{ROLE} = 'admin'"
# A missing role matches nothing, not even documents for all staff.
AUDIENCE = (
    f"({IS_ADMIN} OR ({ROLE} IN ('support_agent', 'reviewer') AND audience = 'all_staff')"
    f" OR ({ROLE} = 'reviewer' AND audience = 'reviewers'))"
)


def upgrade() -> None:
    # Trusted by PostgreSQL, so the database owner may install it.
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")
    op.create_table(
        "policy_documents",
        sa.Column("org_id", sa.Text, sa.ForeignKey("organizations.org_id"), primary_key=True),
        sa.Column("policy_id", sa.Text, primary_key=True),
        sa.Column("audience", sa.Text, nullable=False),
        sa.Column("created_at", TIMESTAMP, nullable=False),
        sa.CheckConstraint(
            "audience IN ('all_staff', 'reviewers', 'admins')", name="ck_policy_documents_audience"
        ),
    )
    op.create_table(
        "policy_versions",
        sa.Column("org_id", sa.Text, primary_key=True),
        sa.Column("policy_id", sa.Text, primary_key=True),
        sa.Column("version", sa.Integer, primary_key=True),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("effective_from", TIMESTAMP, nullable=False),
        sa.Column("effective_to", TIMESTAMP),
        sa.Column("source_format", sa.Text, nullable=False),
        sa.Column("source_text", sa.Text, nullable=False),
        sa.Column("source_hash", sa.Text, nullable=False),
        sa.Column("ingestion_status", sa.Text, nullable=False),
        sa.Column("ingestion_message", sa.Text),
        sa.Column("chunker", sa.Text, nullable=False),
        sa.Column("uploaded_by", sa.Text),
        sa.Column("uploaded_at", TIMESTAMP, nullable=False),
        sa.Column("published_at", TIMESTAMP),
        sa.Column("withdrawn_at", TIMESTAMP),
        sa.ForeignKeyConstraint(
            ["org_id", "policy_id"],
            ["policy_documents.org_id", "policy_documents.policy_id"],
            name="fk_policy_versions_document",
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "uploaded_by"],
            ["memberships.org_id", "memberships.user_id"],
            name="fk_policy_versions_uploader",
        ),
        sa.CheckConstraint("version >= 1", name="ck_policy_versions_number"),
        sa.CheckConstraint(
            "status IN ('draft', 'published', 'withdrawn')", name="ck_policy_versions_status"
        ),
        sa.CheckConstraint(
            "source_format IN ('markdown', 'text')", name="ck_policy_versions_format"
        ),
        sa.CheckConstraint(
            "ingestion_status IN ('ready', 'failed')", name="ck_policy_versions_ingestion"
        ),
        sa.CheckConstraint(
            "status <> 'published' OR (ingestion_status = 'ready' AND published_at IS NOT NULL)",
            name="ck_policy_versions_published_ready",
        ),
        sa.CheckConstraint("effective_to > effective_from", name="ck_policy_versions_dates"),
    )
    # The database itself guarantees that at most one version is in force at any moment.
    op.execute(
        """
        ALTER TABLE policy_versions ADD CONSTRAINT ex_policy_versions_no_overlap
        EXCLUDE USING gist (
            org_id WITH =, policy_id WITH =, tstzrange(effective_from, effective_to) WITH &&
        ) WHERE (status = 'published')
        """
    )
    # The same text with the same start is the same version.
    op.create_index(
        "uq_policy_versions_same_source",
        "policy_versions",
        ["org_id", "policy_id", "source_hash", "effective_from"],
        unique=True,
        postgresql_where=sa.text("status <> 'withdrawn'"),
    )
    op.create_table(
        "policy_passages",
        sa.Column("org_id", sa.Text, primary_key=True),
        sa.Column("passage_id", sa.Text, primary_key=True),
        sa.Column("policy_id", sa.Text, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("section", sa.Text, nullable=False),
        sa.Column("heading", sa.Text),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("start_offset", sa.Integer, nullable=False),
        sa.Column("end_offset", sa.Integer, nullable=False),
        sa.Column("content_hash", sa.Text, nullable=False),
        sa.Column(
            "search_vector",
            TSVECTOR,
            sa.Computed(
                # Without "<", PostgreSQL cannot mistake text such as <order number> for an
                # HTML tag and leave it out of the index.
                "setweight(to_tsvector('english', translate(coalesce(heading, ''), '<', ' ')), 'A')"
                " || setweight(to_tsvector('english', translate(text, '<', ' ')), 'B')",
                persisted=True,
            ),
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "policy_id", "version"],
            ["policy_versions.org_id", "policy_versions.policy_id", "policy_versions.version"],
            name="fk_policy_passages_version",
        ),
        sa.UniqueConstraint(
            "org_id", "policy_id", "version", "position", name="uq_policy_passages_position"
        ),
        sa.CheckConstraint(
            "start_offset >= 0 AND end_offset - start_offset = char_length(text)",
            name="ck_policy_passages_offsets",
        ),
    )
    op.create_index(
        "ix_policy_passages_search", "policy_passages", ["search_vector"], postgresql_using="gin"
    )

    # Row-level security repeats the API's organization, audience and draft rules.
    visible = {
        "policy_documents": f"{ORG} AND {AUDIENCE}",
        "policy_versions": (
            f"{ORG} AND ({IS_ADMIN} OR published_at IS NOT NULL) AND EXISTS ("
            "SELECT 1 FROM policy_documents d WHERE d.org_id = policy_versions.org_id"
            " AND d.policy_id = policy_versions.policy_id)"
        ),
        "policy_passages": (
            f"{ORG} AND EXISTS (SELECT 1 FROM policy_versions v"
            " WHERE v.org_id = policy_passages.org_id"
            " AND v.policy_id = policy_passages.policy_id AND v.version = policy_passages.version)"
        ),
    }
    for table, condition in visible.items():
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY {table}_read ON {table} FOR SELECT TO {APP} USING ({condition})")
        op.execute(
            f"CREATE POLICY {table}_add ON {table} FOR INSERT TO {APP}"
            f" WITH CHECK ({ORG} AND {IS_ADMIN})"
        )
        op.execute(f"GRANT SELECT, INSERT ON {table} TO {APP}")
    op.execute(
        f"CREATE POLICY policy_versions_change ON policy_versions FOR UPDATE TO {APP}"
        f" USING ({ORG} AND {IS_ADMIN})"
    )
    # Only lifecycle columns can change. Source text and passages never can.
    op.execute(
        "GRANT UPDATE (status, effective_to, published_at, withdrawn_at)"
        f" ON policy_versions TO {APP}"
    )


def downgrade() -> None:
    op.execute("DROP POLICY policy_passages_read ON policy_passages")
    op.execute("DROP POLICY policy_versions_read ON policy_versions")
    for table in ("policy_passages", "policy_versions", "policy_documents"):
        op.drop_table(table)
    op.execute("DROP EXTENSION btree_gist")

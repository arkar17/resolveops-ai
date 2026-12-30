"""Organizations, users, memberships, sessions, cases and audit events.

Revision ID: 0001
Revises:
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

APP = "resolveops_app"
# Empty or missing settings match no row, so a forgotten context returns nothing.
ORG = "org_id = current_setting('app.org_id', true)"
TIMESTAMP = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "organizations",
        sa.Column("org_id", sa.Text, primary_key=True),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("timezone", sa.Text, nullable=False),
    )
    op.create_table(
        "users",
        sa.Column("user_id", sa.Text, primary_key=True),
        sa.Column("display_name", sa.Text, nullable=False),
    )
    op.create_table(
        "memberships",
        sa.Column("org_id", sa.Text, sa.ForeignKey("organizations.org_id"), primary_key=True),
        sa.Column("user_id", sa.Text, sa.ForeignKey("users.user_id"), primary_key=True),
        sa.Column("role", sa.Text, nullable=False),
        sa.UniqueConstraint("user_id", name="uq_memberships_one_org_per_user"),
        sa.CheckConstraint(
            "role IN ('admin', 'support_agent', 'reviewer')", name="ck_memberships_role"
        ),
    )
    op.create_table(
        "sessions",
        sa.Column("token_hash", sa.Text, primary_key=True),
        sa.Column("user_id", sa.Text, sa.ForeignKey("users.user_id"), nullable=False),
        sa.Column("auth_method", sa.Text, nullable=False),
        sa.Column("created_at", TIMESTAMP, nullable=False),
        sa.Column("expires_at", TIMESTAMP, nullable=False),
        sa.Column("revoked_at", TIMESTAMP),
    )
    op.create_table(
        "cases",
        sa.Column("case_id", sa.Text, primary_key=True),
        sa.Column("org_id", sa.Text, nullable=False),
        sa.Column("order_id", sa.Text, nullable=False),
        sa.Column("type", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("customer_question", sa.Text, nullable=False),
        sa.Column("created_by", sa.Text, nullable=False),
        sa.Column("created_at", TIMESTAMP, nullable=False),
        sa.UniqueConstraint("org_id", "case_id", name="uq_cases_org_case"),
        # The creator must belong to the same organization as the case.
        sa.ForeignKeyConstraint(
            ["org_id", "created_by"],
            ["memberships.org_id", "memberships.user_id"],
            name="fk_cases_creator_membership",
        ),
        sa.CheckConstraint("type IN ('delivery_delay')", name="ck_cases_type"),
        sa.CheckConstraint(
            "status IN ('open', 'investigating', 'investigation_failed', 'investigated', "
            "'awaiting_approval', 'executing', 'action_completed', 'closed')",
            name="ck_cases_status",
        ),
    )
    op.create_index("ix_cases_org_created", "cases", ["org_id", "created_at", "case_id"])
    op.create_table(
        "audit_events",
        sa.Column("event_id", sa.Text, primary_key=True),
        sa.Column("org_id", sa.Text, sa.ForeignKey("organizations.org_id"), nullable=False),
        sa.Column("occurred_at", TIMESTAMP, nullable=False),
        sa.Column("actor_type", sa.Text, nullable=False),
        sa.Column("actor_id", sa.Text, nullable=False),
        sa.Column("actor_role", sa.Text),
        sa.Column("event_type", sa.Text, nullable=False),
        sa.Column("case_id", sa.Text),
        sa.Column("target_type", sa.Text, nullable=False),
        sa.Column("target_id", sa.Text, nullable=False),
        sa.Column("request_id", sa.Text),
        sa.Column("details", JSONB, nullable=False),
        # An event cannot point at another organization's case.
        sa.ForeignKeyConstraint(
            ["org_id", "case_id"], ["cases.org_id", "cases.case_id"], name="fk_audit_events_case"
        ),
        sa.CheckConstraint("actor_type IN ('user', 'system')", name="ck_audit_events_actor_type"),
    )
    op.create_index(
        "ix_audit_events_org_occurred", "audit_events", ["org_id", "occurred_at", "event_id"]
    )
    op.create_index(
        "ix_audit_events_org_case", "audit_events", ["org_id", "case_id", "occurred_at"]
    )

    # Row-level security is a second barrier behind the filters in the API's queries.
    policies = {
        "organizations": ORG,
        "memberships": f"{ORG} OR user_id = current_setting('app.user_id', true)",
        # memberships is itself filtered, so only colleagues and the user are visible.
        "users": "EXISTS (SELECT 1 FROM memberships m WHERE m.user_id = users.user_id)",
        "cases": ORG,
        "audit_events": ORG,
    }
    for table, condition in policies.items():
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY {table}_isolation ON {table} TO {APP} USING ({condition})")

    op.execute(f"GRANT SELECT ON organizations, users, memberships, alembic_version TO {APP}")
    op.execute(f"GRANT SELECT, INSERT ON sessions, cases, audit_events TO {APP}")
    op.execute(f"GRANT UPDATE (revoked_at) ON sessions TO {APP}")


def downgrade() -> None:
    for table in ("audit_events", "cases", "sessions", "memberships", "users", "organizations"):
        if table == "memberships":
            op.execute("DROP POLICY users_isolation ON users")
        op.drop_table(table)

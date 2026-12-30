"""Separate who created a case from who works on it.

Seeded cases named a support agent as their creator, although the audit trail correctly
says that the seed process created them. This corrects the cases. Audit events are
history and are not changed.

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("cases", sa.Column("assigned_to", sa.Text))
    op.create_foreign_key(
        "fk_cases_assignee_membership",
        "cases",
        "memberships",
        ["org_id", "assigned_to"],
        ["org_id", "user_id"],
    )
    op.execute("UPDATE cases SET assigned_to = created_by")
    # From here on, no creator means that the system created the case.
    op.alter_column("cases", "created_by", nullable=True)
    op.execute(
        """
        UPDATE cases c SET created_by = NULL
        WHERE EXISTS (
            SELECT 1 FROM audit_events e
            WHERE e.org_id = c.org_id AND e.case_id = c.case_id
              AND e.event_type = 'case.created' AND e.actor_type = 'system'
        )
        """
    )


def downgrade() -> None:
    op.execute("UPDATE cases SET created_by = assigned_to WHERE created_by IS NULL")
    op.alter_column("cases", "created_by", nullable=False)
    op.drop_column("cases", "assigned_to")

"""One lasting reservation for each submitted question, made before any model is asked.

Revision ID: 0006
Revises: 0005
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

APP = "resolveops_app"
TIMESTAMP = sa.DateTime(timezone=True)
MINE = (
    "org_id = current_setting('app.org_id', true)"
    " AND asked_by = current_setting('app.user_id', true)"
)


def upgrade() -> None:
    op.create_table(
        "answer_requests",
        sa.Column("org_id", sa.Text, primary_key=True),
        sa.Column("asked_by", sa.Text, primary_key=True),
        # Hashes only. This table is kept after the question itself has been deleted.
        sa.Column("key_hash", sa.Text, primary_key=True),
        sa.Column("payload_hash", sa.Text, nullable=False),
        sa.Column("answer_id", sa.Text, nullable=False),
        sa.Column("state", sa.Text, nullable=False, server_default="reserved"),
        sa.Column("attempt", sa.Integer, nullable=False, server_default="1"),
        sa.Column("created_at", TIMESTAMP, nullable=False, server_default=sa.func.now()),
        sa.Column("busy_until", TIMESTAMP, nullable=False),
        sa.ForeignKeyConstraint(
            ["org_id", "asked_by"],
            ["memberships.org_id", "memberships.user_id"],
            name="fk_answer_requests_asked_by",
        ),
        sa.UniqueConstraint("org_id", "answer_id", name="uq_answer_requests_answer"),
        sa.CheckConstraint(
            "state IN ('reserved', 'sent', 'finished', 'discarded')",
            name="ck_answer_requests_state",
        ),
    )
    op.execute("ALTER TABLE answer_requests ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY answer_requests_read ON answer_requests FOR SELECT TO {APP} USING ({MINE})"
    )
    op.execute(
        f"CREATE POLICY answer_requests_add ON answer_requests FOR INSERT TO {APP}"
        f" WITH CHECK ({MINE})"
    )
    op.execute(
        f"CREATE POLICY answer_requests_change ON answer_requests FOR UPDATE TO {APP}"
        f" USING ({MINE}) WITH CHECK ({MINE})"
    )
    # No delete: without its reservation, a repeated request could reach the model again.
    op.execute(f"GRANT SELECT, INSERT ON answer_requests TO {APP}")
    op.execute(f"GRANT UPDATE (state, attempt, busy_until) ON answer_requests TO {APP}")
    # The database itself refuses to go back to a state from which a request can be sent.
    op.execute(
        "CREATE FUNCTION keep_answer_request_state() RETURNS trigger LANGUAGE plpgsql AS $$"
        " BEGIN"
        " IF OLD.state IN ('finished', 'discarded') AND NEW.state <> OLD.state"
        " OR OLD.state = 'sent' AND (NEW.state = 'reserved' OR NEW.attempt <> OLD.attempt) THEN"
        " RAISE EXCEPTION 'an answer request cannot go back';"
        " END IF;"
        " RETURN NEW;"
        " END $$"
    )
    op.execute(
        "CREATE TRIGGER keep_answer_request_state BEFORE UPDATE ON answer_requests"
        " FOR EACH ROW EXECUTE FUNCTION keep_answer_request_state()"
    )


def downgrade() -> None:
    op.drop_table("answer_requests")
    op.execute("DROP FUNCTION keep_answer_request_state()")

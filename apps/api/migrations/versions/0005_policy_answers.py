"""Policy answers, with the exact passages that were supplied, and their removal after expiry.

Revision ID: 0005
Revises: 0004
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

APP = "resolveops_app"
TIMESTAMP = sa.DateTime(timezone=True)
ORG = "org_id = current_setting('app.org_id', true)"
MINE = f"{ORG} AND asked_by = current_setting('app.user_id', true)"
FAILURES = "('generation_unavailable', 'invalid_generation', 'evidence_changed')"


def upgrade() -> None:
    op.create_table(
        "policy_answers",
        sa.Column("org_id", sa.Text, primary_key=True),
        sa.Column("answer_id", sa.Text, primary_key=True),
        sa.Column("asked_by", sa.Text, nullable=False),
        sa.Column("asked_at", TIMESTAMP, nullable=False),
        sa.Column("expires_at", TIMESTAMP, nullable=False),
        sa.Column("question", sa.Text, nullable=False),
        sa.Column("outcome", sa.Text, nullable=False),
        sa.Column("failure_code", sa.Text),
        sa.Column("claims", JSONB, nullable=False),
        sa.Column("limitations", JSONB, nullable=False),
        sa.Column("missing_information", JSONB, nullable=False),
        sa.Column("retrieval_method", sa.Text, nullable=False),
        sa.Column("retrieval_configuration", sa.Text, nullable=False),
        sa.Column("retrieval_ms", sa.Integer, nullable=False),
        sa.Column("provider", sa.Text),
        sa.Column("model", sa.Text),
        sa.Column("prompt_version", sa.Text),
        sa.Column("provider_request_id", sa.Text),
        sa.Column("generation_ms", sa.Integer),
        sa.Column("input_tokens", sa.Integer),
        sa.Column("output_tokens", sa.Integer),
        sa.ForeignKeyConstraint(
            ["org_id", "asked_by"],
            ["memberships.org_id", "memberships.user_id"],
            name="fk_policy_answers_asked_by",
        ),
        sa.CheckConstraint(
            "outcome IN ('answered', 'partially_answered', 'insufficient_evidence',"
            " 'conflicting_evidence', 'generation_unavailable', 'invalid_generation',"
            " 'evidence_changed')",
            name="ck_policy_answers_outcome",
        ),
        sa.CheckConstraint(
            f"(failure_code IS NOT NULL) = (outcome IN {FAILURES})",
            name="ck_policy_answers_failure_code",
        ),
    )
    op.create_index(
        "ix_policy_answers_asked_by", "policy_answers", ["org_id", "asked_by", "asked_at"]
    )
    op.create_index("ix_policy_answers_expires_at", "policy_answers", ["expires_at"])
    op.create_table(
        "policy_answer_evidence",
        sa.Column("org_id", sa.Text, primary_key=True),
        sa.Column("answer_id", sa.Text, primary_key=True),
        sa.Column("position", sa.Integer, primary_key=True),
        sa.Column("passage_id", sa.Text, nullable=False),
        sa.ForeignKeyConstraint(
            ["org_id", "answer_id"],
            ["policy_answers.org_id", "policy_answers.answer_id"],
            name="fk_policy_answer_evidence_answer",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "passage_id"],
            ["policy_passages.org_id", "policy_passages.passage_id"],
            name="fk_policy_answer_evidence_passage",
        ),
    )
    owned = (
        "EXISTS (SELECT 1 FROM policy_answers a WHERE a.org_id = policy_answer_evidence.org_id"
        " AND a.answer_id = policy_answer_evidence.answer_id)"
    )
    for table, condition in (
        ("policy_answers", MINE),
        ("policy_answer_evidence", f"{ORG} AND {owned}"),
    ):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY {table}_read ON {table} FOR SELECT TO {APP} USING ({condition})")
        op.execute(
            f"CREATE POLICY {table}_add ON {table} FOR INSERT TO {APP} WITH CHECK ({condition})"
        )
        # No update or delete: an answer cannot be changed after it was saved.
        op.execute(f"GRANT SELECT, INSERT ON {table} TO {APP}")
    # The API may remove expired answers of every organization, and nothing else.
    op.execute(
        "CREATE FUNCTION remove_expired_policy_answers() RETURNS void LANGUAGE sql"
        " SECURITY DEFINER SET search_path = pg_catalog, pg_temp"
        " AS 'DELETE FROM public.policy_answers WHERE expires_at <= now()'"
    )
    op.execute("REVOKE ALL ON FUNCTION remove_expired_policy_answers() FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION remove_expired_policy_answers() TO {APP}")


def downgrade() -> None:
    op.execute("DROP FUNCTION remove_expired_policy_answers()")
    op.drop_table("policy_answer_evidence")
    op.drop_table("policy_answers")

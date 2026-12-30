"""A direct yes or no for a yes-or-no question.

Revision ID: 0007
Revises: 0006
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Empty for every older answer.
    op.add_column("policy_answers", sa.Column("direct_answer", sa.Text))
    op.create_check_constraint(
        "ck_policy_answers_direct_answer",
        "policy_answers",
        "direct_answer IN ('yes', 'no') AND outcome IN ('answered', 'partially_answered')"
        " OR direct_answer IS NULL",
    )


def downgrade() -> None:
    op.drop_column("policy_answers", "direct_answer")

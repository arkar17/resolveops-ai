"""Reopening a case, with the history of every earlier closure.

The case keeps the details of its current closure. Reopening moves them to case_closures, together
with who reopened it and why. That table can only grow.

Revision ID: 0010
Revises: 0009
"""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

APP = "resolveops_app"
TIMESTAMP = sa.DateTime(timezone=True)
ORG = "org_id = current_setting('app.org_id', true)"
ME = "current_setting('app.user_id', true)"
IS_AGENT = "current_setting('app.role', true) = 'support_agent'"


def text(name: str, **options: object) -> sa.Column[str]:
    return sa.Column(name, sa.Text, **({"nullable": False} | options))


def member(column: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["org_id", column],
        ["memberships.org_id", "memberships.user_id"],
        name=f"fk_case_closures_{column}",
    )


def upgrade() -> None:
    # Which request closed the case. Cases that were closed before have none.
    op.add_column("cases", sa.Column("closing_id", sa.Text))
    op.create_check_constraint(
        "ck_cases_closing_id", "cases", "closing_id IS NULL OR status = 'closed'"
    )
    op.execute(f"GRANT UPDATE (closing_id) ON cases TO {APP}")
    op.create_table(
        "case_closures",
        text("org_id", primary_key=True),
        text("reopening_id", primary_key=True),
        text("case_id"),
        text("closing_id", nullable=True),
        text("closed_by"),
        text("close_reason"),
        sa.Column("closed_at", TIMESTAMP, nullable=False),
        text("reopened_by"),
        text("reopen_reason"),
        sa.Column("reopened_at", TIMESTAMP, nullable=False),
        sa.ForeignKeyConstraint(
            ["org_id", "case_id"], ["cases.org_id", "cases.case_id"], name="fk_case_closures_case"
        ),
        member("closed_by"),
        member("reopened_by"),
        sa.UniqueConstraint("org_id", "case_id", "closed_at", name="uq_case_closures_once"),
        sa.CheckConstraint("btrim(reopen_reason) <> ''", name="ck_case_closures_reason"),
        sa.CheckConstraint("reopened_at >= closed_at", name="ck_case_closures_order"),
    )
    op.execute("ALTER TABLE case_closures ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY case_closures_read ON case_closures FOR SELECT TO {APP} USING ({ORG})"
    )
    op.execute(
        f"CREATE POLICY case_closures_add ON case_closures FOR INSERT TO {APP}"
        f" WITH CHECK ({ORG} AND reopened_by = {ME} AND {IS_AGENT})"
    )
    op.execute(f"GRANT SELECT, INSERT ON case_closures TO {APP}")
    triggers()


def triggers() -> None:
    op.execute(
        "CREATE FUNCTION keep_case_closures() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN"
        " IF TG_OP <> 'INSERT' THEN RAISE EXCEPTION 'the closure history cannot change'; END IF;"
        " IF NOT EXISTS (SELECT 1 FROM cases c WHERE c.org_id = NEW.org_id"
        " AND c.case_id = NEW.case_id AND c.status = 'closed'"
        " AND (c.closed_by, c.close_reason, c.closed_at)"
        " = (NEW.closed_by, NEW.close_reason, NEW.closed_at)"
        " AND c.closing_id IS NOT DISTINCT FROM NEW.closing_id) THEN"
        " RAISE EXCEPTION 'this is not the current closure of the case'; END IF;"
        " RETURN NEW; END $$"
    )
    op.execute(
        "CREATE TRIGGER keep_case_closures BEFORE INSERT OR UPDATE OR DELETE ON case_closures"
        " FOR EACH ROW EXECUTE FUNCTION keep_case_closures()"
    )
    case_can_close(
        # Its only way out is "open", after its closure was written to the history.
        " IF NEW.status <> 'open' OR NOT EXISTS (SELECT 1 FROM case_closures h"
        " WHERE h.org_id = OLD.org_id AND h.case_id = OLD.case_id"
        " AND h.closed_at = OLD.closed_at) THEN"
        " RAISE EXCEPTION 'a closed case cannot change'; END IF;"
    )


def case_can_close(if_closed: str) -> None:
    """The function of revision 0009, with another rule for a case that is closed."""
    op.execute(
        "CREATE OR REPLACE FUNCTION case_can_close() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN"
        f" IF OLD.status = 'closed' THEN {if_closed} END IF;"
        " IF NEW.status = 'closed' THEN"
        " IF EXISTS (SELECT 1 FROM tickets t WHERE t.org_id = NEW.org_id"
        " AND t.case_id = NEW.case_id AND t.status = 'open') THEN"
        " RAISE EXCEPTION 'a case with an open ticket cannot close'; END IF;"
        " IF EXISTS (SELECT 1 FROM ticket_proposals p WHERE p.org_id = NEW.org_id"
        " AND p.case_id = NEW.case_id AND p.status = 'pending') THEN"
        " RAISE EXCEPTION 'a case with a waiting proposal cannot close'; END IF;"
        " END IF; RETURN NEW; END $$"
    )


def downgrade() -> None:
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM case_closures) THEN"
        " RAISE EXCEPTION 'the closure history would be lost'; END IF; END $$"
    )
    case_can_close(" RAISE EXCEPTION 'a closed case cannot change';")
    op.drop_table("case_closures")
    op.execute("DROP FUNCTION keep_case_closures()")
    op.drop_column("cases", "closing_id")

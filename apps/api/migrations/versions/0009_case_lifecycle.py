"""Closing tickets and cases, and rule values that an admin confirms when publishing.

Revision ID: 0009
Revises: 0008
"""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

APP = "resolveops_app"
TIMESTAMP = sa.DateTime(timezone=True)
ORG = "org_id = current_setting('app.org_id', true)"
ME = "current_setting('app.user_id', true)"
IS_AGENT = "current_setting('app.role', true) = 'support_agent'"


def upgrade() -> None:
    closing_columns("tickets", "close_outcome")
    op.create_check_constraint(
        "ck_tickets_outcome",
        "tickets",
        "close_outcome IN ('resolved', 'duplicate', 'no_action_required')",
    )
    closing_columns("cases")
    row_security()
    lifecycle_triggers()
    rule_values()


def closing_columns(table: str, *extra: str) -> None:
    columns = ("closed_by", "close_reason", *extra)
    for name in columns:
        op.add_column(table, sa.Column(name, sa.Text))
    op.add_column(table, sa.Column("closed_at", TIMESTAMP))
    op.create_foreign_key(
        f"fk_{table}_closed_by",
        table,
        "memberships",
        ["org_id", "closed_by"],
        ["org_id", "user_id"],
    )
    every = ", ".join((*columns, "closed_at"))
    # All of them on a closed row, and none on any other.
    op.create_check_constraint(
        f"ck_{table}_closed",
        table,
        f"num_nonnulls({every}) = CASE WHEN status = 'closed' THEN {len(columns) + 1} ELSE 0 END",
    )
    op.create_check_constraint(f"ck_{table}_close_reason", table, "btrim(close_reason) <> ''")
    op.execute(f"GRANT UPDATE (status, {every}) ON {table} TO {APP}")


def row_security() -> None:
    closed_by_me = f"closed_by = {ME} AND {IS_AGENT}"
    op.execute(
        f"CREATE POLICY tickets_close ON tickets FOR UPDATE TO {APP}"
        f" USING ({ORG}) WITH CHECK ({ORG} AND status = 'closed' AND {closed_by_me})"
    )
    # Restrictive: it adds to the existing policy of this table and does not replace it.
    op.execute(
        f"CREATE POLICY cases_close ON cases AS RESTRICTIVE FOR UPDATE TO {APP}"
        f" USING (true) WITH CHECK (status <> 'closed' OR {closed_by_me})"
    )


def function(name: str, table: str, events: str, body: str) -> None:
    op.execute(
        f"CREATE FUNCTION {name}() RETURNS trigger LANGUAGE plpgsql AS $$"
        f" BEGIN {body} RETURN NEW; END $$"
    )
    op.execute(
        f"CREATE TRIGGER {name} BEFORE {events} ON {table} FOR EACH ROW EXECUTE FUNCTION {name}()"
    )


def lifecycle_triggers() -> None:
    """The rules of tickets.py again, for a mistake in the code or a second writer."""
    function(
        "keep_closed_ticket",
        "tickets",
        "UPDATE",
        "IF OLD.status = 'closed' THEN RAISE EXCEPTION 'a closed ticket cannot change'; END IF;",
    )
    # The lock conflicts with every change of the case. So a ticket and a closure that happen at
    # the same moment wait for each other, and the second one sees the first.
    function(
        "ticket_needs_open_case",
        "tickets",
        "INSERT",
        "PERFORM 1 FROM cases c WHERE c.org_id = NEW.org_id AND c.case_id = NEW.case_id"
        " FOR SHARE;"
        " IF EXISTS (SELECT 1 FROM cases c WHERE c.org_id = NEW.org_id"
        " AND c.case_id = NEW.case_id AND c.status = 'closed') THEN"
        " RAISE EXCEPTION 'a closed case cannot get a ticket'; END IF;",
    )
    function(
        "case_can_close",
        "cases",
        "UPDATE",
        "IF OLD.status = 'closed' THEN RAISE EXCEPTION 'a closed case cannot change'; END IF;"
        " IF NEW.status = 'closed' THEN"
        " IF EXISTS (SELECT 1 FROM tickets t WHERE t.org_id = NEW.org_id"
        " AND t.case_id = NEW.case_id AND t.status = 'open') THEN"
        " RAISE EXCEPTION 'a case with an open ticket cannot close'; END IF;"
        " IF EXISTS (SELECT 1 FROM ticket_proposals p WHERE p.org_id = NEW.org_id"
        " AND p.case_id = NEW.case_id AND p.status = 'pending') THEN"
        " RAISE EXCEPTION 'a case with a waiting proposal cannot close'; END IF;"
        " END IF;",
    )


def rule_values() -> None:
    """Rule values are set once, together with publishing. Existing versions stay as they are."""
    op.execute(f"GRANT UPDATE (rule_parameters) ON policy_versions TO {APP}")
    function(
        "keep_rule_values",
        "policy_versions",
        "UPDATE",
        "IF OLD.status = 'draft' AND NEW.status = 'published' THEN"
        # The sample policies are loaded by the system. One of them has no rule values.
        " IF NEW.policy_id IN ('POL-DELAY', 'POL-HOLD') AND NEW.rule_parameters IS NULL"
        " AND NEW.uploaded_by IS NOT NULL THEN"
        " RAISE EXCEPTION 'this policy needs rule values'; END IF;"
        " ELSIF NEW.rule_parameters IS DISTINCT FROM OLD.rule_parameters THEN"
        " RAISE EXCEPTION 'rule values cannot change'; END IF;",
    )


def downgrade() -> None:
    for name, table in (
        ("keep_rule_values", "policy_versions"),
        ("case_can_close", "cases"),
        ("ticket_needs_open_case", "tickets"),
        ("keep_closed_ticket", "tickets"),
    ):
        op.execute(f"DROP TRIGGER {name} ON {table}")
        op.execute(f"DROP FUNCTION {name}()")
    op.execute(f"REVOKE UPDATE (rule_parameters) ON policy_versions FROM {APP}")
    op.execute("DROP POLICY cases_close ON cases")
    op.execute("DROP POLICY tickets_close ON tickets")
    op.execute(f"REVOKE UPDATE (status) ON tickets FROM {APP}")
    for table, extra in (("cases", ()), ("tickets", ("close_outcome",))):
        for name in ("closed_by", "close_reason", "closed_at", *extra):
            op.execute(f"ALTER TABLE {table} DROP COLUMN {name} CASCADE")

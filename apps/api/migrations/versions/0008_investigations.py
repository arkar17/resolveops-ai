"""Business records, rule values of policies, investigations, ticket proposals and tickets.

Revision ID: 0008
Revises: 0007
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

APP = "resolveops_app"
TIMESTAMP = sa.DateTime(timezone=True)
ORG = "org_id = current_setting('app.org_id', true)"
ME = "current_setting('app.user_id', true)"
IS_REVIEWER = "current_setting('app.role', true) = 'reviewer'"
BUSINESS = (
    "business_orders",
    "business_payments",
    "business_delivery_events",
    "company_holidays",
)
TYPES = "('carrier_delay', 'record_conflict')"


def text(name: str, **options: object) -> sa.Column[str]:
    return sa.Column(name, sa.Text, **({"nullable": False} | options))


def org() -> sa.Column[str]:
    return sa.Column("org_id", sa.Text, primary_key=True)


def owned() -> sa.Column[str]:
    return sa.Column("org_id", sa.Text, sa.ForeignKey("organizations.org_id"), primary_key=True)


def member(column: str, name: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["org_id", column], ["memberships.org_id", "memberships.user_id"], name=name
    )


def case(name: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["org_id", "case_id"], ["cases.org_id", "cases.case_id"], name=name
    )


def upgrade() -> None:
    op.add_column("policy_versions", sa.Column("rule_parameters", JSONB))
    business_tables()
    investigations()
    ticket_proposals()
    tickets()
    # The status only. The question, order and people of a case still cannot change.
    op.execute(f"GRANT UPDATE (status) ON cases TO {APP}")


def business_tables() -> None:
    """The fictional order, payment and delivery systems, and the holiday calendar."""
    op.create_table(
        "business_orders",
        owned(),
        sa.Column("order_id", sa.Text, primary_key=True),
        sa.Column("placed_at", TIMESTAMP, nullable=False),
        sa.Column("promised_delivery_date", sa.Date, nullable=False),
        text("fulfilment_status"),
        sa.Column("updated_at", TIMESTAMP, nullable=False),
    )
    op.create_table(
        "business_payments",
        owned(),
        sa.Column("payment_id", sa.Text, primary_key=True),
        text("order_id"),
        text("status"),
        text("status_reason", nullable=True),
        sa.Column("updated_at", TIMESTAMP, nullable=False),
        sa.UniqueConstraint("org_id", "order_id", name="uq_business_payments_order"),
    )
    op.create_table(
        "business_delivery_events",
        owned(),
        sa.Column("event_id", sa.Text, primary_key=True),
        text("order_id"),
        text("type"),
        sa.Column("occurred_at", TIMESTAMP, nullable=False),
        sa.Column("recorded_at", TIMESTAMP, nullable=False),
        text("location", nullable=True),
        text("proof_of_delivery_ref", nullable=True),
    )
    op.create_index(
        "ix_business_delivery_events_order",
        "business_delivery_events",
        ["org_id", "order_id", "occurred_at"],
    )
    op.create_table(
        "company_holidays",
        owned(),
        sa.Column("day", sa.Date, primary_key=True),
    )
    for table in BUSINESS:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY {table}_read ON {table} FOR SELECT TO {APP} USING ({ORG})")
        # Reading only: these records belong to other systems.
        op.execute(f"GRANT SELECT ON {table} TO {APP}")


def investigations() -> None:
    op.create_table(
        "investigations",
        org(),
        sa.Column("run_id", sa.Text, primary_key=True),
        text("case_id"),
        text("order_id"),
        sa.Column("as_of", TIMESTAMP, nullable=False),
        text("started_by"),
        text("outcome"),
        text("result"),
        text("reason"),
        text("investigation_type", nullable=True),
        sa.Column("business_days_late", sa.Integer),
        *(
            sa.Column(name, JSONB, nullable=False)
            for name in ("conditions", "policy_versions", "findings", "gaps", "evidence")
        ),
        text("draft_summary", nullable=True),
        text("facts_hash"),
        case("fk_investigations_case"),
        member("started_by", "fk_investigations_started_by"),
        sa.CheckConstraint(
            "outcome IN ('supported', 'partial', 'abstained')", name="ck_investigations_outcome"
        ),
        sa.CheckConstraint(
            "result IN ('eligible', 'not_eligible', 'undetermined')",
            name="ck_investigations_result",
        ),
    )
    op.create_index("ix_investigations_case", "investigations", ["org_id", "case_id", "as_of"])
    protect("investigations", f"started_by = {ME}")


def ticket_proposals() -> None:
    op.create_table(
        "ticket_proposals",
        org(),
        sa.Column("proposal_id", sa.Text, primary_key=True),
        *(text(name) for name in ("case_id", "run_id", "order_id", "investigation_type")),
        *(text(name) for name in ("summary", "payload_hash", "facts_hash", "status")),
        text("proposed_by"),
        sa.Column("proposed_at", TIMESTAMP, nullable=False),
        sa.Column("expires_at", TIMESTAMP, nullable=False),
        text("decided_by", nullable=True),
        sa.Column("decided_at", TIMESTAMP),
        text("decision_reason", nullable=True),
        case("fk_ticket_proposals_case"),
        sa.ForeignKeyConstraint(
            ["org_id", "run_id"],
            ["investigations.org_id", "investigations.run_id"],
            name="fk_ticket_proposals_run",
        ),
        member("proposed_by", "fk_ticket_proposals_proposed_by"),
        member("decided_by", "fk_ticket_proposals_decided_by"),
        sa.UniqueConstraint("org_id", "proposal_id", "status", name="uq_ticket_proposals_status"),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'expired', 'invalidated', 'cancelled')",
            name="ck_ticket_proposals_status",
        ),
        sa.CheckConstraint(f"investigation_type IN {TYPES}", name="ck_ticket_proposals_type"),
        # The database itself refuses a decision by the proposer.
        sa.CheckConstraint("decided_by <> proposed_by", name="ck_ticket_proposals_second_person"),
        sa.CheckConstraint(
            "(status IN ('approved', 'rejected')) = (decided_by IS NOT NULL)",
            name="ck_ticket_proposals_decided",
        ),
        sa.CheckConstraint(
            "status <> 'rejected' OR decision_reason IS NOT NULL",
            name="ck_ticket_proposals_reason",
        ),
    )
    op.create_index(
        "uq_ticket_proposals_pending",
        "ticket_proposals",
        ["org_id", "case_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )
    protect("ticket_proposals", f"status = 'pending' AND proposed_by = {ME}")
    op.execute(
        f"CREATE POLICY ticket_proposals_decide ON ticket_proposals FOR UPDATE TO {APP}"
        f" USING ({ORG}) WITH CHECK ({ORG} AND"
        f" (decided_by IS NULL OR decided_by = {ME} AND {IS_REVIEWER}))"
    )
    # The decision only. The proposed content cannot be changed after submission.
    op.execute(
        "GRANT UPDATE (status, decided_by, decided_at, decision_reason)"
        f" ON ticket_proposals TO {APP}"
    )
    op.execute(
        "CREATE FUNCTION keep_proposal_decision() RETURNS trigger LANGUAGE plpgsql AS $$"
        " BEGIN"
        " IF OLD.status <> 'pending' THEN"
        " RAISE EXCEPTION 'a decided proposal cannot change';"
        " END IF;"
        " RETURN NEW;"
        " END $$"
    )
    op.execute(
        "CREATE TRIGGER keep_proposal_decision BEFORE UPDATE ON ticket_proposals"
        " FOR EACH ROW EXECUTE FUNCTION keep_proposal_decision()"
    )


def tickets() -> None:
    op.create_table(
        "tickets",
        org(),
        sa.Column("ticket_id", sa.Text, primary_key=True),
        *(text(name) for name in ("proposal_id", "proposal_status", "case_id", "order_id")),
        *(text(name) for name in ("investigation_type", "summary", "status")),
        sa.Column("created_at", TIMESTAMP, nullable=False),
        # Together these mean: no ticket without an approved proposal.
        sa.ForeignKeyConstraint(
            ["org_id", "proposal_id", "proposal_status"],
            ["ticket_proposals.org_id", "ticket_proposals.proposal_id", "ticket_proposals.status"],
            name="fk_tickets_approved_proposal",
        ),
        sa.CheckConstraint("proposal_status = 'approved'", name="ck_tickets_proposal_status"),
        case("fk_tickets_case"),
        sa.UniqueConstraint("org_id", "proposal_id", name="uq_tickets_proposal"),
        sa.CheckConstraint("status IN ('open', 'closed')", name="ck_tickets_status"),
        sa.CheckConstraint(f"investigation_type IN {TYPES}", name="ck_tickets_type"),
    )
    op.create_index(
        "uq_tickets_one_open",
        "tickets",
        ["org_id", "order_id", "investigation_type"],
        unique=True,
        postgresql_where=sa.text("status = 'open'"),
    )
    protect("tickets", IS_REVIEWER)


def protect(table: str, may_add: str) -> None:
    """Reading and adding inside the organization. No changes, and no deletion."""
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY {table}_read ON {table} FOR SELECT TO {APP} USING ({ORG})")
    op.execute(
        f"CREATE POLICY {table}_add ON {table} FOR INSERT TO {APP} WITH CHECK ({ORG} AND {may_add})"
    )
    op.execute(f"GRANT SELECT, INSERT ON {table} TO {APP}")


def downgrade() -> None:
    op.execute(f"REVOKE UPDATE (status) ON cases FROM {APP}")
    op.drop_table("tickets")
    op.drop_table("ticket_proposals")
    op.execute("DROP FUNCTION keep_proposal_decision()")
    op.drop_table("investigations")
    for table in reversed(BUSINESS):
        op.drop_table(table)
    op.drop_column("policy_versions", "rule_parameters")

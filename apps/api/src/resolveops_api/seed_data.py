"""Fictional seed inputs from docs/data-contracts.md, section 5.

Expected evaluation results must never be added here.
"""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from resolveops_api.permissions import Audience, Role

ORGANIZATIONS = {
    "org_northstar": ("Northstar Commerce", "Asia/Singapore"),
    "org_harborlight": ("Harborlight Goods", "Asia/Singapore"),
}


@dataclass(frozen=True)
class DevAccount:
    user_id: str
    display_name: str
    role: Role
    org_id: str

    @property
    def organization_name(self) -> str:
        return ORGANIZATIONS[self.org_id][0]


DEV_ACCOUNTS = (
    DevAccount("usr_agent_01", "Avery Lin", Role.SUPPORT_AGENT, "org_northstar"),
    DevAccount("usr_reviewer_01", "Rowan Hale", Role.REVIEWER, "org_northstar"),
    DevAccount("usr_admin_01", "Morgan Reyes", Role.ADMIN, "org_northstar"),
    DevAccount("usr_hl_agent_01", "Jamie Okoro", Role.SUPPORT_AGENT, "org_harborlight"),
    DevAccount("usr_hl_admin_01", "Sam Whitlock", Role.ADMIN, "org_harborlight"),
)


@dataclass(frozen=True)
class SeedCase:
    case_id: str
    org_id: str
    order_id: str
    assigned_to: str
    created_at: datetime
    customer_question: str


SEED_CASES = (
    SeedCase(
        "case_0001",
        "org_northstar",
        "NS-1001",
        "usr_agent_01",
        datetime.fromisoformat("2026-03-13T09:58:00+08:00"),
        "My order was due last Friday. Where is it?",
    ),
    SeedCase(
        "case_0002",
        "org_northstar",
        "NS-1002",
        "usr_agent_01",
        datetime.fromisoformat("2026-03-16T13:55:00+08:00"),
        "My order is almost a week late. Has the carrier lost it?",
    ),
    SeedCase(
        "case_0003",
        "org_northstar",
        "NS-1003",
        "usr_agent_01",
        datetime.fromisoformat("2026-03-13T15:50:00+08:00"),
        "Tracking said delivered, but I have nothing. What happened?",
    ),
    SeedCase(
        "case_hl_0001",
        "org_harborlight",
        "HL-2001",
        "usr_hl_agent_01",
        datetime.fromisoformat("2026-03-13T11:00:00+08:00"),
        "Can you tell me when my garden chairs will arrive?",
    ),
)


@dataclass(frozen=True)
class SeedPolicy:
    """One version. Its text is in seed_corpus/<org_id>/<policy_id>.v<version>.<suffix>."""

    org_id: str
    policy_id: str
    version: int
    title: str
    audience: Audience
    first_day: date
    published_at: datetime
    suffix: str = "md"
    # Confirmed values for code, see policy_rules.py. Null for a policy without any.
    rules: dict[str, Any] | None = None

    @property
    def filename(self) -> str:
        return f"{self.policy_id}.v{self.version}.{self.suffix}"


def _policy(
    org_id: str,
    policy_id: str,
    version: int,
    title: str,
    first_day: str,
    published_on: str,
    audience: Audience = Audience.ALL_STAFF,
    suffix: str = "md",
    rules: dict[str, Any] | None = None,
) -> SeedPolicy:
    return SeedPolicy(
        org_id,
        policy_id,
        version,
        title,
        audience,
        date.fromisoformat(first_day),
        datetime.fromisoformat(f"{published_on}T09:00:00+08:00"),
        suffix,
        rules,
    )


def _delay_rules(days: int, during_hold: bool = False, **sections: str) -> dict[str, Any]:
    return {
        "delay_threshold_business_days": days,
        "conflict_ticket_allowed": True,
        "conflict_ticket_during_hold": during_hold,
        "sections": {
            "counting": "2",
            "threshold": "3",
            "conflict": "4",
            "duplicates": "5",
            **sections,
        },
    }


def _hold_rules(*blocked: str) -> dict[str, Any]:
    return {"blocked_ticket_types": list(blocked), "sections": {"release": "1", "tickets": "2"}}


DELAY_TITLE = "Delivery Delay Investigation Policy"
HOLD_TITLE = "Payment Hold and Fulfilment Policy"
# In publishing order: version 2 of POL-DELAY ends version 1. The recorded evaluations use exactly
# these versions, so they never change. Later versions are in NEW_POLICY_VERSIONS.
SEED_POLICIES = (
    _policy(
        "org_northstar",
        "POL-DELAY",
        1,
        DELAY_TITLE,
        "2025-07-01",
        "2025-06-20",
        rules=_delay_rules(5),
    ),
    _policy(
        "org_northstar",
        "POL-DELAY",
        2,
        DELAY_TITLE,
        "2026-03-01",
        "2026-02-20",
        rules=_delay_rules(3),
    ),
    _policy(
        "org_northstar",
        "POL-HOLD",
        1,
        HOLD_TITLE,
        "2025-07-01",
        "2025-06-20",
        rules=_hold_rules("carrier_delay", "record_conflict"),
    ),
    _policy(
        "org_northstar",
        "POL-COMMS",
        1,
        "Customer Communication Policy",
        "2025-10-01",
        "2025-09-22",
    ),
    _policy(
        "org_northstar",
        "POL-REVIEW",
        1,
        "Ticket Reviewer Guide",
        "2025-10-01",
        "2025-09-22",
        Audience.REVIEWERS,
    ),
    _policy(
        "org_northstar",
        "POL-HOURS",
        1,
        "Support Desk Hours",
        "2025-07-01",
        "2025-06-20",
        suffix="txt",
    ),
    _policy("org_harborlight", "POL-DELAY", 1, "Late Delivery Policy", "2025-07-01", "2025-06-20"),
)

# The owner's decisions of 2026-12-30 (D-044).
NEW_POLICY_VERSIONS = (
    _policy(
        "org_northstar",
        "POL-DELAY",
        3,
        DELAY_TITLE,
        "2026-12-30",
        "2026-12-29",
        rules=_delay_rules(3, during_hold=True, possession="1", cancelled="3"),
    ),
    _policy(
        "org_northstar",
        "POL-HOLD",
        2,
        HOLD_TITLE,
        "2026-12-30",
        "2026-12-29",
        rules=_hold_rules("carrier_delay"),
    ),
)

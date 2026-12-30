"""The policy versions that decide a delivery-delay investigation, and the values that code needs.

Code never reads a rule out of the text. A version carries its values in "rule_parameters", with
the sections that state them, so that a finding can quote the exact passage. An admin confirms them
when publishing (confirm_rules). A version from before that check can be without them. It can be
read and searched, but it never permits a ticket.
"""

import re
from collections.abc import Mapping, Set
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from resolveops_api.eligibility import DelayRule, HoldRule, InvestigationType
from resolveops_api.errors import ApiError
from resolveops_api.models import CompanyHoliday, PolicyDocument, PolicyPassage, PolicyVersion
from resolveops_api.permissions import READABLE_AUDIENCES, Role

DELAY_POLICY = "POL-DELAY"
HOLD_POLICY = "POL-HOLD"


class RuleParameters(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    # Which section states a rule, for example {"threshold": "3"}.
    sections: dict[str, str]


class DelayParameters(RuleParameters):
    delay_threshold_business_days: int = Field(ge=0, le=365)
    conflict_ticket_allowed: bool = False
    conflict_ticket_during_hold: bool = False
    conflict_ticket_when_cancelled: bool = False


class HoldParameters(RuleParameters):
    # Not strict, because JSON has only text for these values.
    model_config = ConfigDict(strict=False)

    blocked_ticket_types: list[InvestigationType]


# The policies that decide about tickets. Publishing one of them needs rule values.
RULES: dict[str, type[DelayParameters] | type[HoldParameters]] = {
    DELAY_POLICY: DelayParameters,
    HOLD_POLICY: HoldParameters,
}
# The rules whose section a finding can quote: the ones that must be stated, and the optional ones.
SECTIONS = {
    DELAY_POLICY: (
        {"counting", "threshold"},
        {"conflict", "possession", "cancelled", "duplicates"},
    ),
    HOLD_POLICY: ({"release", "tickets"}, set[str]()),
}
NUMBER_WORDS = [
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
]


def confirm_rules(
    policy_id: str, values: Mapping[str, Any] | None, sections: Mapping[str, str]
) -> dict[str, Any] | None:
    """Check what an admin entered against the version that is about to be published.

    Code can check the form, the sections and the number of days. Whether a sentence really
    permits something is for the admin to read, so the page shows the text beside the form.
    """
    kind = RULES.get(policy_id)
    if kind is None:
        if values is not None:
            raise ApiError(422, "rule_values_not_used", "This policy does not use rule values.")
        return None
    if values is None:
        raise ApiError(
            422,
            "rule_values_required",
            "This policy decides about tickets. Confirm its rule values to publish it.",
        )
    try:
        rules = kind.model_validate(values)
    except ValidationError as error:
        # The names and rules only. Submitted values are not echoed.
        raise invalid_rules(
            *(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}." for e in error.errors())
        ) from None
    needed, optional = SECTIONS[policy_id]
    problems = [f"Say which section states “{t}”." for t in sorted(needed - rules.sections.keys())]
    if rules.sections.keys() - needed - optional:
        problems.append("There is a section for an unknown rule.")
    problems += [
        f"This version has no section for “{topic}” with that number."
        for topic, section in sorted(rules.sections.items())
        if topic in needed | optional and section not in sections
    ]
    if isinstance(rules, DelayParameters):
        problems += _delay_problems(rules, sections)
    if problems:
        raise invalid_rules(*problems)
    return rules.model_dump(mode="json")


def _delay_problems(rules: DelayParameters, sections: Mapping[str, str]) -> list[str]:
    problems = []
    days = rules.delay_threshold_business_days
    stated = sections.get(rules.sections.get("threshold", ""))
    words = [str(days), *NUMBER_WORDS[days : days + 1]]
    if stated is not None and not re.search(rf"\b({'|'.join(words)})\b", stated, re.IGNORECASE):
        problems.append(f"The threshold section does not contain the number {days}.")
    special = rules.conflict_ticket_during_hold or rules.conflict_ticket_when_cancelled
    if special and not rules.conflict_ticket_allowed:
        problems.append(
            "A record-conflict ticket during a hold or for a cancelled order also needs the "
            "general permission for record-conflict tickets."
        )
    if (special or rules.conflict_ticket_allowed) and "conflict" not in rules.sections:
        problems.append("Say which section permits record-conflict tickets.")
    return problems


def invalid_rules(*problems: str) -> ApiError:
    return ApiError(422, "invalid_rule_values", " ".join(problems))


@dataclass(frozen=True)
class Passage:
    passage_id: str
    text: str
    content_hash: str


@dataclass(frozen=True)
class PolicyInForce:
    version_id: str  # For example POL-DELAY@3.
    # Null if the version has no usable rule parameters.
    rules: DelayParameters | HoldParameters | None
    passages: dict[str, Passage] = field(default_factory=dict)

    def passage(self, topic: str) -> Passage | None:
        return self.passages.get(self.rules.sections.get(topic, "")) if self.rules else None


@dataclass(frozen=True)
class Policies:
    """None means that no version is in force, or none that this user may read."""

    delay: PolicyInForce | None
    hold: PolicyInForce | None
    holidays: Set[date]

    @property
    def version_ids(self) -> list[str]:
        return [p.version_id for p in (self.delay, self.hold) if p is not None]

    def delay_rule(self, timezone: str) -> DelayRule | None:
        rules = self.delay.rules if self.delay else None
        if not isinstance(rules, DelayParameters):
            return None
        return DelayRule(
            rules.delay_threshold_business_days,
            timezone,
            self.holidays,
            rules.conflict_ticket_allowed,
            rules.conflict_ticket_during_hold,
            rules.conflict_ticket_when_cancelled,
        )

    def hold_rule(self) -> HoldRule | None:
        """Without a hold policy nothing is forbidden. With an unreadable one, nobody knows."""
        if self.hold is None:
            return HoldRule()
        rules = self.hold.rules
        if not isinstance(rules, HoldParameters):
            return None
        return HoldRule(frozenset(rules.blocked_ticket_types))


def load_policies(db: Session, org_id: str, role: Role, as_of: datetime) -> Policies:
    return Policies(
        _in_force(db, org_id, role, as_of, DELAY_POLICY, DelayParameters),
        _in_force(db, org_id, role, as_of, HOLD_POLICY, HoldParameters),
        frozenset(db.scalars(select(CompanyHoliday.day).where(CompanyHoliday.org_id == org_id))),
    )


def _in_force(
    db: Session,
    org_id: str,
    role: Role,
    as_of: datetime,
    policy_id: str,
    kind: type[DelayParameters] | type[HoldParameters],
) -> PolicyInForce | None:
    version = db.scalar(
        select(PolicyVersion)
        .join(
            PolicyDocument,
            (PolicyDocument.org_id == PolicyVersion.org_id)
            & (PolicyDocument.policy_id == PolicyVersion.policy_id),
        )
        .where(
            PolicyVersion.org_id == org_id,
            PolicyVersion.policy_id == policy_id,
            PolicyVersion.status == "published",
            func.tstzrange(PolicyVersion.effective_from, PolicyVersion.effective_to).op("@>")(
                as_of
            ),
            PolicyDocument.audience.in_(READABLE_AUDIENCES[role]),
        )
        .execution_options(populate_existing=True)
    )
    if version is None:
        return None
    version_id = f"{policy_id}@{version.version}"
    try:
        rules = kind.model_validate(version.rule_parameters)
    except ValidationError:
        return PolicyInForce(version_id, None)
    passages = db.scalars(
        select(PolicyPassage).where(
            PolicyPassage.org_id == org_id,
            PolicyPassage.policy_id == policy_id,
            PolicyPassage.version == version.version,
        )
    )
    return PolicyInForce(
        version_id,
        rules,
        {p.section: Passage(p.passage_id, p.text, p.content_hash) for p in passages},
    )

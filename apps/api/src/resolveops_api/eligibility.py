"""May an investigation ticket be proposed for this order? Code decides, never a model (D-005).

A pure function: it reads nothing, writes nothing and knows no user. The caller supplies records
that it was allowed to read, and the rules of the policy versions in force. The owner's readings of
the policies are in decision D-044.
"""

from collections.abc import Set
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo

from resolveops_api.records import (
    DeliveryEvent,
    Events,
    EventType,
    FulfilmentStatus,
    Lookup,
    LookupStatus,
    Order,
    Payment,
    PaymentStatus,
    Source,
)


class InvestigationType(StrEnum):
    CARRIER_DELAY = "carrier_delay"
    RECORD_CONFLICT = "record_conflict"


class Result(StrEnum):
    ELIGIBLE = "eligible"
    NOT_ELIGIBLE = "not_eligible"
    UNDETERMINED = "undetermined"


# The only events whose documented meaning is that a carrier took the parcel (data-contracts.md,
# section 2). A label or a facility scan does not say that. If a carrier documents that one of its
# scans means acceptance, the tool for its system must report that scan as CARRIER_ACCEPTED.
POSSESSION_EVENTS = frozenset(
    {EventType.HANDED_TO_CARRIER, EventType.PICKUP_CONFIRMED, EventType.CARRIER_ACCEPTED}
)


@dataclass(frozen=True)
class Records:
    order: Lookup[Order]
    payment: Lookup[Payment]
    events: Lookup[Events]

    @property
    def missing(self) -> dict[Source, LookupStatus]:
        """Every source without a record, and why."""
        lookups = {
            Source.ORDER: self.order.status,
            Source.PAYMENT: self.payment.status,
            Source.DELIVERY: self.events.status,
        }
        return {s: status for s, status in lookups.items() if status != LookupStatus.FOUND}


@dataclass(frozen=True)
class DelayRule:
    """From the delay policy in force at the time of the investigation."""

    threshold_business_days: int
    timezone: str
    holidays: Set[date]
    # Only a policy that says so explicitly permits a ticket for conflicting records.
    conflict_ticket_allowed: bool = False
    # These two need their own explicit permission, beside the one above.
    conflict_ticket_during_hold: bool = False
    conflict_ticket_when_cancelled: bool = False


@dataclass(frozen=True)
class HoldRule:
    """The ticket types that the policy explicitly forbids while a payment holds the order."""

    blocks: Set[InvestigationType] = frozenset()


@dataclass(frozen=True)
class Condition:
    text: str
    met: bool


@dataclass(frozen=True)
class Eligibility:
    result: Result
    reason: str  # A fixed code, never free text.
    investigation_type: InvestigationType | None = None
    business_days_late: int | None = None
    # All conditions of the carrier-delay rule, met or not, so that no explanation loses one.
    conditions: tuple[Condition, ...] = ()


def complete_business_days(promised: date, today: date, holidays: Set[date]) -> int:
    """Between the two dates. Neither the promised date nor today counts."""
    days = (promised + timedelta(days=n) for n in range(1, (today - promised).days))
    return sum(day.weekday() < 5 and day not in holidays for day in days)


def delivered_events(events: Events) -> Events:
    return tuple(e for e in events if e.type == EventType.DELIVERED)


def possession_event(events: Events) -> DeliveryEvent | None:
    """The first event that confirms that a carrier has the parcel."""
    return next((e for e in events if e.type in POSSESSION_EVENTS), None)


def movement_after_delivery(events: Events) -> DeliveryEvent | None:
    delivered = [e.occurred_at for e in delivered_events(events)]
    not_movement = (EventType.DELIVERED, EventType.LABEL_CREATED)
    return next(
        (
            e
            for e in events
            if delivered and e.type not in not_movement and e.occurred_at > min(delivered)
        ),
        None,
    )


def records_conflict(status: FulfilmentStatus, events: Events) -> bool:
    """A delivered event that another record contradicts.

    Two records must disagree. Missing evidence alone is a gap and never a conflict, for example a
    "delivered" status without a delivered event, or a delivered event without proof.
    """
    if not delivered_events(events):
        return False
    return status != FulfilmentStatus.DELIVERED or movement_after_delivery(events) is not None


def on_hold(order: Order, payment: Payment) -> bool:
    return order.status == FulfilmentStatus.ON_HOLD or payment.status != PaymentStatus.CAPTURED


def evaluate(
    org_id: str,
    order_id: str,
    records: Records,
    rule: DelayRule | None,
    hold: HoldRule | None,
    as_of: datetime,
    open_tickets: Set[InvestigationType],
) -> Eligibility:
    """Anything unknown gives "undetermined", which never permits a ticket.

    No rule means that no usable policy is in force. No hold rule means that a hold policy exists
    but its rules are not known. If there is no hold policy at all, pass an empty HoldRule.
    """
    if as_of.tzinfo is None:
        raise ValueError("as_of needs a time zone")
    order, payment, events = records.order.record, records.payment.record, records.events.record
    for record in (order, payment, *(events or ())):
        if record is not None and (record.org_id, record.order_id) != (org_id, order_id):
            raise ValueError("a record belongs to another organization or order")
    if order is None or payment is None or events is None:
        failed = records.order.failed or records.payment.failed or records.events.failed
        reason = "source_unavailable" if failed else "record_not_found"
        return Eligibility(Result.UNDETERMINED, reason)
    if rule is None:
        return Eligibility(Result.UNDETERMINED, "no_delay_rule")

    today = as_of.astimezone(ZoneInfo(rule.timezone)).date()
    late = complete_business_days(order.promised_delivery_date, today, rule.holidays)
    possession = possession_event(events) is not None
    conditions = (
        Condition("The payment is captured.", payment.status == PaymentStatus.CAPTURED),
        Condition("An event confirms that a carrier has the parcel.", possession),
        Condition("There is no delivered event.", not delivered_events(events)),
        Condition(
            f"At least {rule.threshold_business_days} complete business days have passed"
            " since the promised delivery date.",
            late >= rule.threshold_business_days,
        ),
    )

    def decide(result: Result, reason: str, kind: InvestigationType | None = None) -> Eligibility:
        return Eligibility(result, reason, kind, late, conditions)

    conflict = records_conflict(order.status, events)
    if order.status == FulfilmentStatus.CANCELLED and not (
        conflict and rule.conflict_ticket_when_cancelled
    ):
        return decide(Result.NOT_ELIGIBLE, "order_cancelled")
    if order.status == FulfilmentStatus.DELIVERED and not delivered_events(events):
        return decide(Result.UNDETERMINED, "delivery_not_supported")
    kind = InvestigationType.RECORD_CONFLICT if conflict else InvestigationType.CARRIER_DELAY
    if on_hold(order, payment):
        if hold is None:
            return decide(Result.UNDETERMINED, "hold_rule_unknown")
        if kind in hold.blocks:
            return decide(Result.NOT_ELIGIBLE, "on_hold")
    if conflict and not rule.conflict_ticket_allowed:
        return decide(Result.NOT_ELIGIBLE, "conflict_ticket_not_allowed")
    # That the hold policy does not forbid the ticket is not yet a permission.
    if conflict and on_hold(order, payment) and not rule.conflict_ticket_during_hold:
        return decide(Result.NOT_ELIGIBLE, "conflict_ticket_not_allowed_on_hold")
    if conflict and not possession:
        return decide(Result.UNDETERMINED, "possession_not_confirmed")
    if not conflict and not all(condition.met for condition in conditions):
        return decide(Result.NOT_ELIGIBLE, "conditions_not_met")
    if kind in open_tickets:
        return decide(Result.NOT_ELIGIBLE, "open_ticket_exists", kind)
    return decide(Result.ELIGIBLE, kind.value, kind)

"""The investigation, as plain typed functions. No model is involved.

    read_records -> decide -> explain

Each step takes values and returns a value. Only read_records calls the outside, through read-only
tools. Nothing here opens a transaction, saves or proposes anything, so the same steps can later
become the nodes of a LangGraph graph without a change to their rules (D-045).
"""

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Literal, Protocol
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from resolveops_api.eligibility import (
    POSSESSION_EVENTS,
    Eligibility,
    InvestigationType,
    Records,
    Result,
    delivered_events,
    evaluate,
    movement_after_delivery,
    on_hold,
    possession_event,
    records_conflict,
)
from resolveops_api.observability import timed
from resolveops_api.policy_rules import DELAY_POLICY, HOLD_POLICY, Passage, Policies, PolicyInForce
from resolveops_api.records import (
    DeliveryEvent,
    Failure,
    FulfilmentStatus,
    Lookup,
    LookupStatus,
    Order,
    Payment,
    PaymentStatus,
    RecordTools,
    Source,
)

Outcome = Literal["supported", "partial", "abstained"]


class Evidence(BaseModel):
    """One value or passage, as it was when it was read."""

    evidence_id: str
    kind: Literal["business_record", "policy_passage"]
    source_id: str = Field(description="For example delivery_event:dev_1001_3 or POL-DELAY@3#3.")
    field: str | None
    value: str | None
    quote: str | None
    content_hash: str
    captured_at: datetime


class Finding(BaseModel):
    text: str
    evidence_ids: list[str]


class Gap(BaseModel):
    kind: Literal["missing", "conflict", "source_unavailable"]
    description: str


@dataclass(frozen=True)
class Request:
    org_id: str
    order_id: str
    timezone: str
    as_of: datetime


@dataclass(frozen=True)
class Explanation:
    outcome: Outcome
    findings: list[Finding]
    gaps: list[Gap]
    evidence: list[Evidence]
    draft_summary: str | None


@dataclass(frozen=True)
class ClosedTicket:
    """An earlier ticket for the same order. It does not forbid a new one."""

    ticket_id: str
    investigation_type: InvestigationType
    outcome: str
    closed_at: datetime


@dataclass(frozen=True)
class Investigation:
    records: Records
    eligibility: Eligibility
    explanation: Explanation
    policy_versions: list[str]
    facts_hash: str
    # True if a system gave no usable answer, so nothing can be concluded from a changed hash.
    source_failed: bool
    records_ms: float = field(default=0, compare=False)

    @property
    def lookups(self) -> tuple[Lookup[Any], ...]:
        return (self.records.order, self.records.payment, self.records.events)


def investigate(
    request: Request,
    tools: RecordTools,
    policies: Policies,
    open_tickets: Mapping[InvestigationType, str],
    closed_tickets: Sequence[ClosedTicket] = (),
) -> Investigation:
    with timed() as timer:
        records = read_records(tools, request.order_id)
    eligibility = decide(request, records, policies, open_tickets)
    return Investigation(
        records,
        eligibility,
        explain(request, records, policies, eligibility, closed_tickets),
        policies.version_ids,
        facts_hash(records, policies, eligibility, open_tickets, closed_tickets),
        records.order.failed or records.payment.failed or records.events.failed,
        timer.ms,
    )


def read_records(tools: RecordTools, order_id: str) -> Records:
    order = tools.order(order_id)
    if order.status == LookupStatus.NOT_FOUND:
        # Nothing else is asked about an order that this organization does not have.
        return Records(order, Lookup(LookupStatus.NOT_FOUND), Lookup(LookupStatus.NOT_FOUND))
    return Records(order, tools.payment(order_id), tools.delivery_events(order_id))


def decide(
    request: Request,
    records: Records,
    policies: Policies,
    open_tickets: Mapping[InvestigationType, str],
) -> Eligibility:
    return evaluate(
        request.org_id,
        request.order_id,
        records,
        policies.delay_rule(request.timezone),
        policies.hold_rule(),
        request.as_of,
        open_tickets.keys(),
    )


def facts_hash(
    records: Records,
    policies: Policies,
    eligibility: Eligibility,
    open_tickets: Mapping[InvestigationType, str],
    closed_tickets: Sequence[ClosedTicket] = (),
) -> str:
    """The material facts of requirement APR-8. The time is not one of them."""
    order, payment, events = records.order, records.payment, records.events
    kind = eligibility.investigation_type
    facts = {
        "order": [order.status, _parts(order.record, "status", "promised_delivery_date")],
        "payment": [payment.status, _parts(payment.record, "payment_id", "status")],
        "events": [
            events.status,
            [
                _parts(e, "event_id", "type", "proof_of_delivery_ref")
                + [str(e.occurred_at.timestamp())]
                for e in events.record or ()
            ],
        ],
        "policies": policies.version_ids,
        "open_ticket": open_tickets.get(kind) if kind else None,
    }
    # Work that was finished in the meantime is a new fact, so that an older proposal does not
    # repeat it. Without such work the hash is the same as before closing existed.
    finished = sorted(t.ticket_id for t in closed_tickets if t.investigation_type == kind)
    if finished:
        facts["closed_tickets"] = finished
    return digest(facts)


def _parts(record: object, *names: str) -> list[str | None]:
    values = [getattr(record, name, None) for name in names]
    return [None if value is None else str(value) for value in values]


def digest(value: object) -> str:
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return f"sha256:{hashlib.sha256(text.encode()).hexdigest()}"


# --- Explanation: fixed sentences, each with the evidence behind it ---

SOURCE_NAMES = {
    Source.ORDER: "order system",
    Source.PAYMENT: "payment system",
    Source.DELIVERY: "delivery system",
}
FAILURE_TEXT: dict[Failure | None, str] = {
    Failure.TIMEOUT: "The {name} did not answer in time.",
    Failure.DENIED: "The {name} refused access. An administrator must correct this.",
    Failure.NOT_CONFIGURED: "The {name} is not connected. An administrator must correct this.",
}
DECISIONS = {
    "carrier_delay": "All conditions for a carrier-delay ticket are met.",
    "record_conflict": "The records conflict, and the policy allows a record-conflict ticket.",
    "order_cancelled": "The order is cancelled, so no delivery investigation ticket may be opened.",
    "delivery_not_supported": "The order status is “delivered”, but no delivery event supports it. "
    "Whether a ticket is permitted cannot be decided.",
    "on_hold": "Payment holds this order, and the policy forbids this ticket during a hold.",
    "hold_rule_unknown": "Payment holds this order, and the hold policy has no confirmed rules for "
    "tickets. Whether a ticket is permitted cannot be decided.",
    "conflict_ticket_not_allowed": "The records conflict, but the policy does not explicitly allow "
    "a ticket for that.",
    "conflict_ticket_not_allowed_on_hold": "The records conflict while payment holds this order, "
    "but the policy does not explicitly allow a ticket for that.",
    "possession_not_confirmed": "The records conflict, but no event confirms that a carrier ever "
    "had the parcel. Whether a ticket is permitted cannot be decided.",
    "conditions_not_met": "Not all conditions for a carrier-delay ticket are met.",
    "open_ticket_exists": "A ticket of this type is already open for this order.",
}
# The section that states the rule behind each decision.
DECISION_TOPICS = {
    "carrier_delay": "threshold",
    "conditions_not_met": "threshold",
    "order_cancelled": "cancelled",
    "record_conflict": "conflict",
    "delivery_not_supported": "conflict",
    "conflict_ticket_not_allowed": "conflict",
    "conflict_ticket_not_allowed_on_hold": "conflict",
    "possession_not_confirmed": "possession",
    "open_ticket_exists": "duplicates",
}


class _Evidence:
    """Collects evidence, and gives each item one ID however often it is cited."""

    def __init__(self, captured_at: datetime, zone: ZoneInfo) -> None:
        self.items: list[Evidence] = []
        self._ids: dict[tuple[str, str | None], str] = {}
        self._captured_at, self._zone = captured_at, zone

    def record(self, source_id: str, field: str, value: object) -> str:
        text = None if value is None else str(value)
        return self._add("business_record", source_id, field, text, None, digest([field, text]))

    def event(self, event: DeliveryEvent) -> str:
        value = f"{event.type}, {event.occurred_at.astimezone(self._zone).isoformat()}"
        return self.record(f"delivery_event:{event.event_id}", "type, occurred_at", value)

    def passage(self, passage: Passage | None) -> list[str]:
        if passage is None:
            return []
        source, text = passage.passage_id, passage.text
        return [self._add("policy_passage", source, None, None, text, passage.content_hash)]

    def _add(
        self,
        kind: Literal["business_record", "policy_passage"],
        source_id: str,
        field: str | None,
        value: str | None,
        quote: str | None,
        content_hash: str,
    ) -> str:
        key = (source_id, field)
        if key not in self._ids:
            self._ids[key] = f"ev_{len(self.items) + 1:04}"
            self.items.append(
                Evidence(
                    evidence_id=self._ids[key],
                    kind=kind,
                    source_id=source_id,
                    field=field,
                    value=value,
                    quote=quote,
                    content_hash=content_hash,
                    captured_at=self._captured_at,
                )
            )
        return self._ids[key]


def explain(
    request: Request,
    records: Records,
    policies: Policies,
    eligibility: Eligibility,
    closed_tickets: Sequence[ClosedTicket] = (),
) -> Explanation:
    zone = ZoneInfo(request.timezone)
    evidence = _Evidence(request.as_of, zone)
    findings: list[Finding] = []
    gaps: list[Gap] = []

    def say(text: str, *evidence_ids: str) -> None:
        findings.append(Finding(text=text, evidence_ids=list(evidence_ids)))

    def miss(kind: Literal["missing", "conflict", "source_unavailable"], description: str) -> None:
        gaps.append(Gap(kind=kind, description=description))

    if records.order.status == LookupStatus.NOT_FOUND:
        miss("missing", f"Order {request.order_id} does not exist in this organization.")
        return Explanation("abstained", findings, gaps, evidence.items, None)
    failures = {
        Source.ORDER: records.order.failure,
        Source.PAYMENT: records.payment.failure,
        Source.DELIVERY: records.events.failure,
    }
    for source, status in records.missing.items():
        name = SOURCE_NAMES[source]
        if status == LookupStatus.NOT_FOUND:
            miss("missing", f"The {name} has no record for this order.")
        elif status == LookupStatus.UNAVAILABLE:
            miss(
                "source_unavailable",
                FAILURE_TEXT.get(failures[source], "The {name} could not be read.").format(
                    name=name
                )
                + " This does not mean that it has no record.",
            )
        else:
            miss(
                "source_unavailable",
                f"The {name} sent a record that this version cannot understand.",
            )

    order, payment, events = records.order.record, records.payment.record, records.events.record
    if order is not None:
        _explain_order(order, evidence, say)
    if payment is not None:
        _explain_payment(payment, evidence, say, miss)
    if events is not None:
        if not events:
            none = evidence.record(f"delivery_events:{request.order_id}", "number_of_events", 0)
            say("The delivery system answered, and has no events for this order.", none)
        else:
            last = events[-1]
            say(f"The last delivery event is {_event(last, zone)}.", evidence.event(last))
            possession = possession_event(events)
            if possession is not None:
                say(
                    f"A carrier received the parcel, according to {_event(possession, zone)}.",
                    evidence.event(possession),
                )
            else:
                known = ", ".join(sorted(words(t) for t in POSSESSION_EVENTS))
                rule = policies.delay.passage("possession") if policies.delay else None
                say(
                    f"No event confirms that a carrier has the parcel. One of these is needed: "
                    f"{known}. A shipping label or a facility scan "
                    "is not enough.",
                    *(evidence.event(e) for e in events),
                    *evidence.passage(rule),
                )
                miss("missing", "No confirmed handover, pickup or acceptance by a carrier.")
        for delivered in delivered_events(events):
            if delivered.proof_of_delivery_ref is None:
                record = f"delivery_event:{delivered.event_id}"
                proof = evidence.record(record, "proof_of_delivery_ref", None)
                say(
                    "The delivered event has no proof of delivery.",
                    evidence.event(delivered),
                    proof,
                )
                miss("missing", "There is no proof of delivery.")
        if order is not None and records_conflict(order.status, events):
            _explain_conflict(order, records, zone, evidence, say)
            miss(
                "conflict",
                "The records disagree about the delivery. Do not say that the parcel was "
                "delivered or lost.",
            )

    for ticket in closed_tickets:
        closed = ticket.closed_at.astimezone(zone)
        say(
            f"An earlier {words(ticket.investigation_type)} ticket for this order was closed on "
            f"{day_text(closed.date())} as “{words(ticket.outcome)}”.",
            evidence.record(
                f"ticket:{ticket.ticket_id}",
                "outcome, closed_at",
                f"{ticket.outcome}, {closed.isoformat()}",
            ),
        )
    _explain_decision(request, records, policies, eligibility, evidence, say, miss)

    unclear = any(gap.kind != "missing" for gap in gaps)
    outcome: Outcome = "supported"
    if order is None:
        outcome = "abstained"
    elif unclear or eligibility.result == Result.UNDETERMINED:
        outcome = "partial"
    summary = _draft_summary(records, eligibility, zone)
    return Explanation(outcome, findings, gaps, evidence.items, summary)


def _explain_order(order: Order, evidence: _Evidence, say: _Say) -> None:
    source = f"order:{order.order_id}"
    say(
        f"The order status is “{words(order.status)}”. "
        f"The promised delivery date is {day_text(order.promised_delivery_date)}.",
        evidence.record(source, "fulfilment_status", order.status),
        evidence.record(source, "promised_delivery_date", order.promised_delivery_date),
    )


def _explain_payment(payment: Payment, evidence: _Evidence, say: _Say, miss: _Miss) -> None:
    source = f"payment:{payment.payment_id}"
    status = evidence.record(source, "status", payment.status)
    if payment.status == PaymentStatus.CAPTURED:
        say("The payment is captured.", status)
        return
    say(f"The payment is “{words(payment.status)}”, not captured.", status)
    if payment.status_reason is None:
        evidence.record(source, "status_reason", None)
        miss(
            "missing",
            "The payment record gives no reason for its status. Do not suggest one. "
            "The Payments team can help.",
        )
    else:
        # Text from another system: shown as a quotation, never as our own statement.
        reason = evidence.record(source, "status_reason", payment.status_reason)
        say(f"The payment record gives this reason: “{payment.status_reason}”.", reason)


def _explain_conflict(
    order: Order, records: Records, zone: ZoneInfo, evidence: _Evidence, say: _Say
) -> None:
    events = records.events.record or ()
    first = delivered_events(events)[0]
    later = movement_after_delivery(events)
    if later is not None:
        say(
            f"The records conflict: {_event(first, zone)} is followed by {_event(later, zone)}.",
            evidence.event(first),
            evidence.event(later),
        )
    if order.status != FulfilmentStatus.DELIVERED:
        say(
            f"The records conflict: there is a delivered event, but the order status is "
            f"“{words(order.status)}”.",
            evidence.event(first),
            evidence.record(f"order:{order.order_id}", "fulfilment_status", order.status),
        )


def _explain_decision(
    request: Request,
    records: Records,
    policies: Policies,
    eligibility: Eligibility,
    evidence: _Evidence,
    say: _Say,
    miss: _Miss,
) -> None:
    order, payment = records.order.record, records.payment.record
    for policy, policy_id in ((policies.delay, DELAY_POLICY), (policies.hold, HOLD_POLICY)):
        if policy is not None and policy.rules is None:
            miss(
                "missing",
                f"{policy.version_id} is in force, but nobody has confirmed its rule values.",
            )
        elif policy is None and policy_id == DELAY_POLICY:
            miss("missing", "No delivery-delay policy is in force. No ticket may be proposed.")
    if order is None or payment is None or policies.delay is None or policies.delay.rules is None:
        return
    promised = evidence.record(
        f"order:{order.order_id}", "promised_delivery_date", order.promised_delivery_date
    )
    held = on_hold(order, payment)
    if held and policies.hold is not None:
        say(
            "Payment holds this order.",
            evidence.record(f"order:{order.order_id}", "fulfilment_status", order.status),
            evidence.record(f"payment:{payment.payment_id}", "status", payment.status),
            *evidence.passage(policies.hold.passage("release")),
        )
    # During a hold or after a cancellation, the promised date is not active.
    if eligibility.business_days_late is not None and eligibility.reason not in (
        "on_hold",
        "order_cancelled",
    ):
        days = eligibility.business_days_late
        today = day_text(request.as_of.astimezone(ZoneInfo(request.timezone)).date())
        say(
            f"{days} complete business {'day has' if days == 1 else 'days have'} passed between "
            f"the promised delivery date and {today}, without counting either date.",
            promised,
            *evidence.passage(policies.delay.passage("counting")),
        )
    text = DECISIONS.get(eligibility.reason)
    if text is not None:
        by: PolicyInForce | None = policies.delay
        topic = DECISION_TOPICS.get(eligibility.reason, "")
        if eligibility.reason == "on_hold":
            by, topic = policies.hold, "tickets"
        say(text, *evidence.passage(by.passage(topic) if by else None))
    if eligibility.reason == "carrier_delay":
        miss("missing", "No delivery event explains why the parcel has not arrived.")


def _draft_summary(records: Records, eligibility: Eligibility, zone: ZoneInfo) -> str | None:
    """A neutral first text for the ticket. The agent can change it, and a reviewer reads it."""
    events = records.events.record
    if eligibility.result != Result.ELIGIBLE or not events:
        return None
    if eligibility.investigation_type == InvestigationType.RECORD_CONFLICT:
        first = delivered_events(events)[0]
        later = movement_after_delivery(events)
        other = (
            f"it is followed by {_event(later, zone)}"
            if later is not None
            else "the order status does not say delivered"
        )
        return f"The records conflict: there is {_event(first, zone)}, but {other}."
    days = eligibility.business_days_late
    return (
        f"The last delivery event is {_event(events[-1], zone)}. The order is {days} complete "
        "business days past its promised delivery date."
    )


class _Say(Protocol):
    def __call__(self, text: str, *evidence_ids: str) -> None: ...


class _Miss(Protocol):
    def __call__(
        self, kind: Literal["missing", "conflict", "source_unavailable"], description: str
    ) -> None: ...


def words(code: str) -> str:
    return code.replace("_", " ")


def day_text(day: date) -> str:
    return f"{day.day} {day:%B %Y}"


def _event(event: DeliveryEvent, zone: ZoneInfo) -> str:
    when = event.occurred_at.astimezone(zone)
    place = f" at {event.location}" if event.location else ""
    return f"“{words(event.type)}”{place} on {day_text(when.date())}, {when:%H:%M}"

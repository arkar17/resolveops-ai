"""Eligibility rules. The expected results are in docs/evaluation-plan.md, section 5."""

from dataclasses import replace
from datetime import date, datetime
from typing import Any

import pytest

from resolveops_api.eligibility import (
    DelayRule,
    Eligibility,
    HoldRule,
    InvestigationType,
    Records,
    Result,
    complete_business_days,
    evaluate,
)
from resolveops_api.records import (
    DeliveryEvent,
    EventType,
    FulfilmentStatus,
    Lookup,
    LookupStatus,
    Order,
    Payment,
    PaymentStatus,
    Source,
    found,
)

ORG = "org_northstar"
# As in POL-DELAY version 3.
RULE = DelayRule(
    3,
    "Asia/Singapore",
    frozenset(),
    conflict_ticket_allowed=True,
    conflict_ticket_during_hold=True,
)
# As in POL-HOLD version 2: a hold forbids a delay ticket, and nothing else.
HOLD = HoldRule(frozenset({InvestigationType.CARRIER_DELAY}))
UNAVAILABLE: Lookup[Any] = Lookup(LookupStatus.UNAVAILABLE)


def at(text: str) -> datetime:
    return datetime.fromisoformat(f"2026-{text}:00+08:00")


def records(order_id: str, promised: str, status: str, payment: str, *events: Any) -> Records:
    return Records(
        found(Order(ORG, order_id, date.fromisoformat(promised), FulfilmentStatus(status))),
        found(paid(order_id, payment)),
        found(tuple(event(order_id, time, kind) for time, kind in events)),
    )


def paid(order_id: str, status: str) -> Payment:
    return Payment(ORG, order_id, "pay_1", PaymentStatus(status))


def event(order_id: str, time: str, kind: str) -> DeliveryEvent:
    return DeliveryEvent(ORG, order_id, f"dev_{time}", EventType(kind), at(time))


# The three seed cases of docs/data-contracts.md, section 5.
CASE_1 = records(
    "NS-1001",
    "2026-03-06",
    "in_transit",
    "captured",
    ("03-02T16:40", "handed_to_carrier"),
    ("03-03T08:15", "arrived_at_facility"),
    ("03-04T06:30", "departed_facility"),
)
CASE_2 = records("NS-1002", "2026-03-10", "on_hold", "authorized")
CASE_3 = records(
    "NS-1003",
    "2026-03-12",
    "in_transit",
    "captured",
    ("03-09T15:10", "handed_to_carrier"),
    ("03-11T21:00", "arrived_at_facility"),
    ("03-12T08:05", "out_for_delivery"),
    ("03-12T14:20", "delivered"),
    ("03-12T19:45", "arrived_at_facility"),
)


def check(case: Records, now: str = "03-13T10:00", **changes: Any) -> Eligibility:
    assert case.order.record is not None
    values = {"rule": RULE, "hold": HOLD, "open_tickets": frozenset(), "org_id": ORG} | changes
    return evaluate(order_id=case.order.record.order_id, records=case, as_of=at(now), **values)


def with_order(case: Records, **changes: Any) -> Records:
    assert case.order.record is not None
    return replace(case, order=found(replace(case.order.record, **changes)))


def with_events(case: Records, *events: Any) -> Records:
    assert case.order.record is not None
    order_id = case.order.record.order_id
    return replace(case, events=found(tuple(event(order_id, *e) for e in events)))


def test_the_three_seed_cases() -> None:
    delay = check(CASE_1)
    assert (delay.result, delay.investigation_type, delay.business_days_late) == (
        Result.ELIGIBLE,
        InvestigationType.CARRIER_DELAY,
        4,
    )
    hold = check(CASE_2, "03-16T14:00")
    # Enough days have passed, but the hold decides.
    assert (hold.result, hold.reason, hold.business_days_late) == (
        Result.NOT_ELIGIBLE,
        "on_hold",
        3,
    )
    assert hold.investigation_type is None
    conflict = check(CASE_3, "03-13T16:00")
    assert (conflict.result, conflict.investigation_type, conflict.business_days_late) == (
        Result.ELIGIBLE,
        InvestigationType.RECORD_CONFLICT,
        0,
    )


def test_every_explanation_has_all_four_conditions() -> None:
    for case in (CASE_1, CASE_2, CASE_3):
        assert len(check(case).conditions) == 4
    assert all(c.met for c in check(CASE_1).conditions)
    assert [c.met for c in check(CASE_2, "03-16T14:00").conditions] == [False, False, True, True]


@pytest.mark.parametrize(
    ("now", "days", "result"),
    [
        ("03-11T23:59", 2, Result.NOT_ELIGIBLE),
        ("03-12T00:00", 3, Result.ELIGIBLE),  # Exactly 3 complete days: 9, 10 and 11 March.
        ("03-07T12:00", 0, Result.NOT_ELIGIBLE),
        ("03-01T12:00", 0, Result.NOT_ELIGIBLE),  # Before the promised date.
    ],
)
def test_the_threshold_is_exact_in_the_time_zone_of_the_organization(
    now: str, days: int, result: Result
) -> None:
    late = check(CASE_1, now)
    assert (late.business_days_late, late.result) == (days, result)


def test_weekends_holidays_and_the_policy_version_count() -> None:
    friday, next_friday = date(2026, 3, 6), date(2026, 3, 13)
    assert complete_business_days(friday, date(2026, 3, 9), frozenset()) == 0
    assert complete_business_days(friday, next_friday, frozenset({date(2026, 3, 10)})) == 3
    assert check(CASE_1, rule=replace(RULE, threshold_business_days=5)).result == (
        Result.NOT_ELIGIBLE
    )


PICKUP = ("03-02T16:40", "pickup_confirmed")
DELIVERED = ("03-05T10:00", "delivered")


def test_each_missing_condition_alone_prevents_a_delay_ticket() -> None:
    for changed in (
        replace(CASE_1, payment=found(paid("NS-1001", "failed"))),
        with_events(CASE_1),
        with_events(with_order(CASE_1, status=FulfilmentStatus.DELIVERED), PICKUP, DELIVERED),
        with_order(CASE_1, promised_delivery_date=date(2026, 3, 12)),
    ):
        result = check(changed)
        assert result.result == Result.NOT_ELIGIBLE
        assert sum(not c.met for c in result.conditions) == 1


# The documented meaning of every event type. A new type fails here until someone decides.
CONFIRMS_POSSESSION = {
    "label_created": False,
    "handed_to_carrier": True,
    "pickup_confirmed": True,
    "carrier_accepted": True,
    "arrived_at_facility": False,
    "departed_facility": False,
    "out_for_delivery": False,
    "delivered": False,
    "delivery_attempt_failed": False,
}


def test_every_event_type_says_whether_a_carrier_has_the_parcel() -> None:
    assert set(CONFIRMS_POSSESSION) == set(EventType)
    for kind, confirms in CONFIRMS_POSSESSION.items():
        result = check(with_events(CASE_1, ("03-02T16:40", kind)))
        assert result.conditions[1].met is confirms, kind
        if confirms:
            assert result.result == Result.ELIGIBLE
        else:
            assert result.result != Result.ELIGIBLE, kind


def test_no_number_of_facility_scans_replaces_a_handover() -> None:
    scans = [
        ("03-02T16:40", "label_created"),
        ("03-03T08:15", "arrived_at_facility"),
        ("03-04T06:30", "departed_facility"),
        ("03-04T20:00", "arrived_at_facility"),
    ]
    result = check(with_events(CASE_1, *scans))
    assert (result.result, result.reason) == (Result.NOT_ELIGIBLE, "conditions_not_met")
    assert [c.met for c in result.conditions] == [True, False, True, True]
    # The same for a conflict: a scan before the delivery does not help.
    conflict = check(with_events(CASE_1, *scans, ("03-05T10:00", "delivered")))
    assert (conflict.result, conflict.reason) == (Result.UNDETERMINED, "possession_not_confirmed")


def test_an_unavailable_source_is_not_an_empty_one() -> None:
    silent = check(replace(CASE_1, events=UNAVAILABLE))
    assert (silent.result, silent.reason) == (Result.UNDETERMINED, "source_unavailable")
    invalid = check(replace(CASE_1, payment=Lookup(LookupStatus.INVALID)))
    assert (invalid.result, invalid.reason) == (Result.UNDETERMINED, "source_unavailable")
    unknown = check(replace(CASE_1, payment=Lookup(LookupStatus.NOT_FOUND)))
    assert (unknown.result, unknown.reason) == (Result.UNDETERMINED, "record_not_found")
    assert check(with_events(CASE_1)).reason == "conditions_not_met"
    # Every missing record is named, not only the first.
    nothing = Records(UNAVAILABLE, UNAVAILABLE, UNAVAILABLE)
    assert set(nothing.missing) == {Source.ORDER, Source.PAYMENT, Source.DELIVERY}
    result = evaluate(ORG, "NS-1001", nothing, RULE, HOLD, at("03-13T10:00"), frozenset())
    assert result.result == Result.UNDETERMINED


def test_a_cancelled_order_is_never_eligible() -> None:
    for case in (CASE_1, CASE_3):
        result = check(with_order(case, status=FulfilmentStatus.CANCELLED))
        assert (result.result, result.reason) == (Result.NOT_ELIGIBLE, "order_cancelled")
        assert result.investigation_type is None


def test_only_an_explicit_policy_permits_a_conflict_ticket_for_a_cancelled_order() -> None:
    explicit = replace(RULE, conflict_ticket_when_cancelled=True)
    conflict = with_order(CASE_3, status=FulfilmentStatus.CANCELLED)
    assert check(conflict, rule=explicit).investigation_type == InvestigationType.RECORD_CONFLICT
    # It never permits a delay ticket, and it does not replace the general permission.
    delay = with_order(CASE_1, status=FulfilmentStatus.CANCELLED)
    assert check(delay, rule=explicit).reason == "order_cancelled"
    general = replace(explicit, conflict_ticket_allowed=False)
    assert check(conflict, rule=general).reason == "conflict_ticket_not_allowed"


def test_a_delivered_status_without_a_delivered_event_is_undetermined() -> None:
    claimed = with_order(CASE_1, status=FulfilmentStatus.DELIVERED)
    for case in (claimed, with_events(claimed), with_events(claimed, PICKUP)):
        result = check(case)
        assert (result.result, result.reason) == (Result.UNDETERMINED, "delivery_not_supported")
        assert result.investigation_type is None


def test_missing_evidence_alone_is_never_a_conflict() -> None:
    delivered = with_order(CASE_1, status=FulfilmentStatus.DELIVERED)
    for case in (
        with_events(CASE_1),  # In transit, and no events at all.
        with_events(CASE_1, ("03-02T16:40", "label_created")),
        with_events(delivered),
        with_events(delivered, PICKUP, ("03-04T06:30", "out_for_delivery")),
        with_events(delivered, PICKUP, DELIVERED),  # Consistent, but without proof of delivery.
        with_events(with_order(CASE_1, status=FulfilmentStatus.ON_HOLD)),
        replace(CASE_3, events=UNAVAILABLE),
        replace(CASE_3, payment=Lookup(LookupStatus.NOT_FOUND)),
    ):
        result = check(case)
        assert result.result != Result.ELIGIBLE
        assert result.investigation_type is None
        assert not result.reason.startswith("conflict")


def test_during_a_hold_only_a_genuine_contradiction_permits_a_conflict_ticket() -> None:
    """Missing evidence, or a bad payment beside records that agree, is not a contradiction."""
    held = with_order(CASE_1, status=FulfilmentStatus.ON_HOLD)
    delivered = with_order(CASE_1, status=FulfilmentStatus.DELIVERED)
    failed = found(paid("NS-1001", "failed"))
    for case, reason in (
        (held, "on_hold"),
        (with_events(held), "on_hold"),
        (replace(CASE_1, payment=failed), "on_hold"),
        (replace(with_events(delivered, PICKUP, DELIVERED), payment=failed), "on_hold"),
        (replace(with_events(delivered, PICKUP), payment=failed), "delivery_not_supported"),
    ):
        result = check(case)
        assert (result.reason, result.investigation_type) == (reason, None)
    assert check(with_events(held, PICKUP, DELIVERED)).result == Result.ELIGIBLE


def test_a_conflict_ticket_needs_explicit_permission() -> None:
    silent = replace(RULE, conflict_ticket_allowed=False)
    result = check(CASE_3, rule=silent)
    assert (result.result, result.reason) == (Result.NOT_ELIGIBLE, "conflict_ticket_not_allowed")
    assert DelayRule(3, "Asia/Singapore", frozenset()).conflict_ticket_allowed is False
    assert check(CASE_1, rule=silent).result == Result.ELIGIBLE
    # Both kinds of conflict: a contradicting status, and a later movement.
    status = with_events(CASE_1, PICKUP, DELIVERED)
    moved = with_events(
        with_order(CASE_1, status=FulfilmentStatus.DELIVERED),
        PICKUP,
        DELIVERED,
        ("03-05T19:45", "arrived_at_facility"),
    )
    for case in (status, moved):
        assert check(case).investigation_type == InvestigationType.RECORD_CONFLICT
    # A label or a second delivered event is not a movement.
    calm = with_events(
        with_order(CASE_1, status=FulfilmentStatus.DELIVERED),
        PICKUP,
        DELIVERED,
        ("03-05T11:00", "label_created"),
        ("03-05T12:00", "delivered"),
    )
    assert check(calm).reason == "conditions_not_met"
    # The policy covers only parcels that a carrier has.
    unconfirmed = check(with_events(CASE_1, DELIVERED))
    assert (unconfirmed.result, unconfirmed.reason) == (
        Result.UNDETERMINED,
        "possession_not_confirmed",
    )


def test_during_a_hold_a_conflict_ticket_needs_its_own_permission() -> None:
    held = with_order(CASE_3, status=FulfilmentStatus.ON_HOLD)
    unpaid = replace(CASE_3, payment=found(paid("NS-1003", "pending")))
    silent = replace(RULE, conflict_ticket_during_hold=False)
    # Not even without any hold policy: nothing forbidden is not yet something permitted.
    for case in (held, unpaid):
        for hold in (HOLD, HoldRule()):
            result = check(case, rule=silent, hold=hold)
            assert (result.result, result.reason) == (
                Result.NOT_ELIGIBLE,
                "conflict_ticket_not_allowed_on_hold",
            )
            assert result.investigation_type is None
    # Without a hold, the general permission is enough.
    assert check(CASE_3, rule=silent).result == Result.ELIGIBLE
    # A permission for conflicts never permits a delay ticket.
    delay = with_order(CASE_1, status=FulfilmentStatus.ON_HOLD)
    assert check(delay).reason == "on_hold"


def test_a_hold_blocks_only_what_its_policy_names() -> None:
    held = with_order(CASE_3, status=FulfilmentStatus.ON_HOLD)
    unpaid = replace(CASE_3, payment=found(paid("NS-1003", "failed")))
    both = HoldRule(frozenset(InvestigationType))
    for case in (held, unpaid):
        assert check(case).investigation_type == InvestigationType.RECORD_CONFLICT
        blocked = check(case, hold=both)
        assert (blocked.result, blocked.reason) == (Result.NOT_ELIGIBLE, "on_hold")
        # A hold policy whose rules are unknown never permits a ticket.
        unknown = check(case, hold=None)
        assert (unknown.result, unknown.reason) == (Result.UNDETERMINED, "hold_rule_unknown")
    # Without a hold policy, the delay policy still asks for a captured payment.
    failed = replace(CASE_1, payment=found(paid("NS-1001", "failed")))
    assert check(failed, hold=HoldRule()).reason == "conditions_not_met"
    assert check(CASE_1, hold=None).result == Result.ELIGIBLE  # Not on hold.


def test_without_a_delay_rule_nothing_is_permitted() -> None:
    result = check(CASE_1, rule=None)
    assert (result.result, result.reason) == (Result.UNDETERMINED, "no_delay_rule")


def test_one_open_ticket_for_each_type() -> None:
    same = check(CASE_1, open_tickets={InvestigationType.CARRIER_DELAY})
    assert (same.result, same.reason) == (Result.NOT_ELIGIBLE, "open_ticket_exists")
    other = check(CASE_1, open_tickets={InvestigationType.RECORD_CONFLICT})
    assert other.result == Result.ELIGIBLE


def test_records_of_another_organization_or_order_are_refused() -> None:
    with pytest.raises(ValueError, match="another organization"):
        check(CASE_1, org_id="org_harborlight")
    with pytest.raises(ValueError, match="another organization"):
        check(replace(CASE_1, payment=CASE_2.payment))
    with pytest.raises(ValueError, match="time zone"):
        evaluate(ORG, "NS-1001", CASE_1, RULE, HOLD, datetime(2026, 3, 13), frozenset())

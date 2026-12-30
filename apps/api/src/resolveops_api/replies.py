"""A first text for a reply to the customer. Fixed sentences, no model, and nothing is sent.

The rules come from POL-COMMS: only facts of the current records, no promises, "we are checking"
where something is missing or conflicting, and nothing internal. So a draft never has a ticket
number, a staff name, a policy, an approval step, an event ID, a facility or a payment reason.

Only the names of dates and events are filled in. Text from other systems is never copied.
"""

from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from resolveops_api.eligibility import (
    Records,
    delivered_events,
    movement_after_delivery,
    possession_event,
    records_conflict,
)
from resolveops_api.records import (
    DeliveryEvent,
    Events,
    EventType,
    FulfilmentStatus,
    Order,
    Payment,
    PaymentStatus,
)
from resolveops_api.workflow import day_text

# Never "delivered": that needs the checks below.
EVENT_TEXT = {
    EventType.LABEL_CREATED: "a shipping label was made",
    EventType.HANDED_TO_CARRIER: "the parcel was handed to the carrier",
    EventType.PICKUP_CONFIRMED: "the carrier picked up the parcel",
    EventType.CARRIER_ACCEPTED: "the carrier accepted the parcel",
    EventType.ARRIVED_AT_FACILITY: "the parcel arrived at a facility",
    EventType.DEPARTED_FACILITY: "the parcel left a facility",
    EventType.OUT_FOR_DELIVERY: "the parcel was out for delivery",
    EventType.DELIVERY_ATTEMPT_FAILED: "a delivery attempt did not succeed",
}
CONFLICT = (
    "Our records about the delivery of this order do not agree with each other. We are checking "
    "them, so we cannot say yet where the parcel is."
)


@dataclass(frozen=True)
class Reply:
    text: str
    # The records behind the sentences, for the agent only.
    sources: list[str]


class _Lines:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.sources: list[str] = []

    def say(self, text: str, *about: Order | Payment | DeliveryEvent) -> None:
        self.lines.append(text)
        for item in about:
            source = _source(item)
            if source not in self.sources:
                self.sources.append(source)


def _source(item: Order | Payment | DeliveryEvent) -> str:
    if isinstance(item, DeliveryEvent):
        return f"delivery_event:{item.event_id}"
    if isinstance(item, Payment):
        return f"payment:{item.payment_id}"
    return f"order:{item.order_id}"


def draft_reply(
    records: Records, timezone: str, now: datetime, ticket_open: bool = False
) -> Reply | None:
    """Null if there is no order, because then nothing is verified."""
    order, payment = records.order.record, records.payment.record
    events = records.events.record or ()
    if order is None:
        return None
    zone, out = ZoneInfo(timezone), _Lines()
    if order.status == FulfilmentStatus.CANCELLED:
        out.say("Our records show that this order is cancelled.", order)
    if records_conflict(order.status, events):
        first = delivered_events(events)[0]
        later = movement_after_delivery(events)
        out.say(CONFLICT, order, first, *((later,) if later else ()))
    elif delivered_events(events):
        _delivered(out, order, events, zone)
    elif order.status == FulfilmentStatus.DELIVERED:
        out.say(
            "We do not have a confirmed delivery on record, so we cannot say yet where the parcel "
            "is. We are checking this.",
            order,
        )
    elif order.status != FulfilmentStatus.CANCELLED:
        _on_its_way(out, order, payment, events, zone, now)
    if ticket_open:
        out.say("We have opened an investigation into the delivery of this order.")
    text = "\n\n".join(
        (
            "Hello,",
            f"Thank you for contacting us about order {order.order_id}.",
            *out.lines,
            "If you have any questions, please reply to this message.",
            "Kind regards,\nCustomer Support",
        )
    )
    return Reply(text, out.sources)


def _delivered(out: _Lines, order: Order, events: Events, zone: ZoneInfo) -> None:
    delivered = delivered_events(events)
    day = day_text(delivered[0].occurred_at.astimezone(zone).date())
    out.say(f"Our records show that the parcel was delivered on {day}.", order, delivered[0])
    if all(event.proof_of_delivery_ref is None for event in delivered):
        out.say("We do not have a proof of delivery on record, and we are checking this.")


def _on_its_way(
    out: _Lines,
    order: Order,
    payment: Payment | None,
    events: Events,
    zone: ZoneInfo,
    now: datetime,
) -> None:
    possession = possession_event(events)
    if payment is None:
        out.say("We are still checking the payment details of this order.", order)
        held = order.status == FulfilmentStatus.ON_HOLD
    elif payment.status != PaymentStatus.CAPTURED:
        held = True
        if possession is None:
            out.say(
                "This order has not been released for delivery, because the payment is not "
                "confirmed. We are checking this.",
                payment,
                order,
            )
        else:
            out.say(
                "The payment for this order is not confirmed in our records. We are checking this.",
                payment,
            )
    else:
        held = order.status == FulfilmentStatus.ON_HOLD
        if held:
            out.say("This order is on hold in our records. We are checking the reason.", order)

    if possession is not None:
        last = events[-1]
        day = day_text(last.occurred_at.astimezone(zone).date())
        out.say(f"The latest update that we have is from {day}: {EVENT_TEXT[last.type]}.", last)
    elif not held:
        out.say(
            "We do not have a confirmation yet that a carrier has the parcel. We are checking "
            "this.",
            order,
        )
    # During a hold, the planned date is not active.
    if not held and order.promised_delivery_date < now.astimezone(zone).date():
        out.say(
            f"The planned delivery date was {day_text(order.promised_delivery_date)}. We are sorry "
            "for the delay, and we are checking what happened.",
            order,
        )

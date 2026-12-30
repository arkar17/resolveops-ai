"""Fictional records. See docs/data-contracts.md, section 5."""

from dataclasses import dataclass
from datetime import datetime

# The client name in its token, and the organizations it may read.
GRANTS = (("resolveops-api", "org_northstar"), ("resolveops-api", "org_harborlight"))


@dataclass(frozen=True)
class SeedOrder:
    """One order with its payment and delivery events, as three other systems would have them."""

    order_id: str
    placed_at: str
    promised: str
    status: str
    payment: str
    # Time, type and location.
    events: tuple[tuple[str, str, str], ...] = ()
    payment_reason: str | None = None
    org_id: str = "org_northstar"

    @property
    def number(self) -> str:
        """For example 1001 for NS-1001, or hl_2001 for HL-2001."""
        prefix, number = self.order_id.split("-")
        return number if prefix == "NS" else f"{prefix.lower()}_{number}"


def seed_time(text: str) -> datetime:
    return datetime.fromisoformat(f"2026-{text}:00+08:00")


WAREHOUSE = "Northstar Warehouse"
SEED_ORDERS = (
    SeedOrder(
        "NS-1001",
        "02-27T11:05",
        "2026-03-06",
        "in_transit",
        "captured",
        (
            ("03-02T16:40", "handed_to_carrier", WAREHOUSE),
            ("03-03T08:15", "arrived_at_facility", "Hub East"),
            ("03-04T06:30", "departed_facility", "Hub East"),
        ),
    ),
    SeedOrder("NS-1002", "03-04T09:30", "2026-03-10", "on_hold", "authorized"),
    SeedOrder(
        "NS-1003",
        "03-06T13:20",
        "2026-03-12",
        "in_transit",
        "captured",
        (
            ("03-09T15:10", "handed_to_carrier", WAREHOUSE),
            ("03-11T21:00", "arrived_at_facility", "Hub West"),
            ("03-12T08:05", "out_for_delivery", "Hub West"),
            ("03-12T14:20", "delivered", "Customer area"),
            ("03-12T19:45", "arrived_at_facility", "Hub West"),
        ),
    ),
    # These have no sample case. They are for trying the rules of D-044.
    SeedOrder(
        "NS-1004",
        "03-02T10:00",
        "2026-03-09",
        "cancelled",
        "captured",
        (("03-04T12:00", "pickup_confirmed", WAREHOUSE),),
    ),
    SeedOrder(
        "NS-1005",
        "03-03T10:00",
        "2026-03-11",
        "delivered",
        "captured",
        (
            ("03-05T12:00", "carrier_accepted", "Hub East"),
            ("03-11T09:00", "out_for_delivery", "Hub East"),
        ),
    ),
    SeedOrder(
        "NS-1006",
        "03-02T15:00",
        "2026-03-09",
        "in_transit",
        "captured",
        (("03-03T09:00", "label_created", WAREHOUSE),),
    ),
    SeedOrder(
        "NS-1007",
        "03-05T15:00",
        "2026-03-12",
        "on_hold",
        "failed",
        (
            ("03-06T09:00", "carrier_accepted", "Hub West"),
            ("03-10T16:00", "delivered", "Customer area"),
        ),
        payment_reason="Card issuer declined",
    ),
    SeedOrder(
        "HL-2001",
        "02-20T10:00",
        "2026-03-04",
        "in_transit",
        "captured",
        (("02-24T10:00", "handed_to_carrier", "Harborlight Freight Depot"),),
        org_id="org_harborlight",
    ),
)

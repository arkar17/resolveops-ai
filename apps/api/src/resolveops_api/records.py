"""The read-only tools for the order, payment and delivery records of the commerce service.

A tool belongs to one organization, which comes from the session. No lookup takes an organization,
so no caller, and no future workflow or model, can ask for another one. commerce.py has the tools
that call the service.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import Any, Protocol

from resolveops_api.errors import ApiError


class FulfilmentStatus(StrEnum):
    ON_HOLD = "on_hold"
    RELEASED = "released"
    IN_TRANSIT = "in_transit"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"


class PaymentStatus(StrEnum):
    PENDING = "pending"
    AUTHORIZED = "authorized"
    CAPTURED = "captured"
    FAILED = "failed"


class EventType(StrEnum):
    LABEL_CREATED = "label_created"
    HANDED_TO_CARRIER = "handed_to_carrier"
    PICKUP_CONFIRMED = "pickup_confirmed"
    CARRIER_ACCEPTED = "carrier_accepted"
    ARRIVED_AT_FACILITY = "arrived_at_facility"
    DEPARTED_FACILITY = "departed_facility"
    OUT_FOR_DELIVERY = "out_for_delivery"
    DELIVERED = "delivered"
    DELIVERY_ATTEMPT_FAILED = "delivery_attempt_failed"


class Source(StrEnum):
    ORDER = "order"
    PAYMENT = "payment"
    DELIVERY = "delivery"


@dataclass(frozen=True)
class Order:
    org_id: str
    order_id: str
    promised_delivery_date: date
    status: FulfilmentStatus


@dataclass(frozen=True)
class Payment:
    org_id: str
    order_id: str
    payment_id: str
    status: PaymentStatus
    status_reason: str | None = None


@dataclass(frozen=True)
class DeliveryEvent:
    org_id: str
    order_id: str
    event_id: str
    type: EventType
    occurred_at: datetime
    location: str | None = None
    proof_of_delivery_ref: str | None = None


class LookupStatus(StrEnum):
    FOUND = "found"
    NOT_FOUND = "not_found"
    UNAVAILABLE = "unavailable"  # The system gave no answer.
    INVALID = "invalid"  # It answered with something that we do not understand.


class Failure(StrEnum):
    """Why there is no usable answer. None of these says anything about the record."""

    TIMEOUT = "timeout"  # It did not answer in time.
    UNREACHABLE = "unreachable"  # No connection, or it broke.
    DENIED = "access_denied"  # It refused our credentials, or this organization.
    TOOL_ERROR = "tool_error"  # It answered that it could not do it.
    NOT_CONFIGURED = "not_configured"
    INVALID_ANSWER = "invalid_answer"


@dataclass(frozen=True)
class Lookup[T]:
    """Four different results, so that "no answer" can never look like "no record"."""

    status: LookupStatus
    record: T | None = None
    failure: Failure | None = None  # Only for "unavailable" and "invalid".

    @property
    def failed(self) -> bool:
        return self.status in (LookupStatus.UNAVAILABLE, LookupStatus.INVALID)


def found[T](record: T) -> Lookup[T]:
    return Lookup(LookupStatus.FOUND, record)


type Events = tuple[DeliveryEvent, ...]


class RecordTools(Protocol):
    """Three lookups, and nothing that writes."""

    def order(self, order_id: str) -> Lookup[Order]: ...

    def payment(self, order_id: str) -> Lookup[Payment]: ...

    def delivery_events(self, order_id: str) -> Lookup[Events]:
        """Oldest first. No events is an answer: an empty tuple, not "not found"."""
        ...


# From the organization of the session to its tools.
type RecordToolsFactory = Callable[[str], RecordTools]


def records_unavailable(*lookups: Lookup[Any]) -> ApiError:
    """The cause that needs a person comes first: waiting does not end a refusal."""
    causes = {lookup.failure for lookup in lookups}
    if Failure.DENIED in causes or Failure.NOT_CONFIGURED in causes:
        return ApiError(
            503,
            "records_access_denied",
            "The commerce service does not give ResolveOps access to these records. Trying again "
            "will not help. Tell your administrator.",
        )
    if Failure.TIMEOUT in causes:
        return ApiError(
            503,
            "records_timeout",
            "The business records took too long to load. Try again in a moment.",
        )
    return ApiError(
        503, "records_unavailable", "The business records could not be read. Try again later."
    )

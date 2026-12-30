# Delivery Delay Investigation Policy

## 1. Scope

This policy covers orders that have been handed to a carrier. It applies to every investigation run while this version is in force, whatever date the order was placed.

A carrier has the parcel only when a delivery event confirms it: a confirmed handover, a confirmed pickup, or acceptance by the carrier. Creating a shipping label does not confirm it. A facility scan alone does not confirm it either, unless the documented meaning of that scan is a handover, a pickup or acceptance.

## 2. Counting business days

Business days are Monday to Friday in the Asia/Singapore timezone, except dates in the company holiday calendar. Count only complete business days after the promised delivery date. Do not count the promised date or the day of the investigation.

## 3. Delay threshold

An order is eligible for a carrier-delay investigation when its payment is captured, it has been handed to a carrier, it has no delivered event, and at least 3 complete business days have passed since the promised delivery date.

A cancelled order is not eligible for any delivery investigation ticket.

## 4. Conflicting delivery records

Records conflict when a delivered event is followed by a later movement event, or when there is a delivered event but the order status is not delivered. This policy allows a record-conflict investigation for these two conflicts only, without waiting for the delay threshold. It also allows one while a payment holds the order. It does not allow one for a cancelled order.

Missing evidence alone is not a conflict. When the order status is delivered but there is no delivered event, the result is undetermined. No ticket may then be proposed.

Staff must not state that the order was delivered or lost until the conflict is resolved.

## 5. One open ticket for each type

An order may have only one open investigation ticket of each type. If a ticket of the same type is already open, use it instead of creating another.

## 6. Approval

A support agent may propose an investigation ticket. A reviewer other than the proposer must approve it before it is created.

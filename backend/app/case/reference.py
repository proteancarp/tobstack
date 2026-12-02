"""Reference_Computation (authoritative) and a separate model of the Dashboard_Logic defect.

Section 1 never uses section 2. Section 2 models the defective SQL in plain Python
for tests and invariant checks; it does not feed the Reconciliation.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from app.case.money import item_net_amount
from app.case.snapshot import SEGMENTS, CaseSnapshot

ELIGIBLE_ORDER_STATUS = "Completed"
ELIGIBLE_REFUND_STATUS = "Completed"


# --------------------------------------------------------------------------
# 1. Reference_Computation
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class ReferenceResult:
    gross_minor_units: int
    refund_total_minor_units: int
    net_sales_minor_units: int
    per_segment_net_revenue: dict[str, int]


def _eligible_order_ids(snap: CaseSnapshot) -> set[int]:
    return {o.order_id for o in snap.orders if o.status == ELIGIBLE_ORDER_STATUS}


def _gross_by_order(snap: CaseSnapshot, eligible: set[int]) -> dict[int, int]:
    out: dict[int, int] = defaultdict(int)
    for it in snap.order_items:
        if it.order_id in eligible:
            out[it.order_id] += item_net_amount(it.quantity, it.unit_price_minor_units, it.discount_minor_units)
    return out


def _refunds_by_order(snap: CaseSnapshot, eligible: set[int]) -> dict[int, int]:
    out: dict[int, int] = defaultdict(int)
    for r in snap.refunds:
        if r.order_id in eligible and r.status == ELIGIBLE_REFUND_STATUS:
            out[r.order_id] += r.amount_minor_units
    return out


def reference_computation(snap: CaseSnapshot) -> ReferenceResult:
    eligible = _eligible_order_ids(snap)
    gross_by_order = _gross_by_order(snap, eligible)
    refund_by_order = _refunds_by_order(snap, eligible)
    gross = sum(gross_by_order.values())
    refunds = sum(refund_by_order.values())

    cust_segment = {c.customer_id: c.customer_segment for c in snap.customers}
    order_segment = {o.order_id: cust_segment[o.customer_id] for o in snap.orders}
    per_segment = {s: 0 for s in SEGMENTS}
    for oid in eligible:
        per_segment[order_segment[oid]] += gross_by_order.get(oid, 0) - refund_by_order.get(oid, 0)

    return ReferenceResult(
        gross_minor_units=gross,
        refund_total_minor_units=refunds,
        net_sales_minor_units=gross - refunds,
        per_segment_net_revenue=per_segment,
    )


# --------------------------------------------------------------------------
# 2. Model of the Dashboard_Logic fan-out defect (not used by section 1)
# --------------------------------------------------------------------------
def refund_overcount_by_order(snap: CaseSnapshot) -> dict[int, int]:
    """Refund_Overcount per Eligible_Order: (item row count - 1) * sum of Eligible_Refund amounts.

    Orders with a zero overcount are omitted.
    """
    eligible = _eligible_order_ids(snap)
    refund_by_order = _refunds_by_order(snap, eligible)
    item_count: dict[int, int] = defaultdict(int)
    for it in snap.order_items:
        item_count[it.order_id] += 1
    result = {}
    for oid, total in refund_by_order.items():
        over = (item_count[oid] - 1) * total
        if over != 0:
            result[oid] = over
    return result


def refund_overcount(snap: CaseSnapshot) -> int:
    """Sum of Refund_Overcounts over all Eligible_Orders."""
    return sum(refund_overcount_by_order(snap).values())


def dashboard_model(snap: CaseSnapshot) -> int:
    """Net sales as the defective Dashboard_Logic computes it.

    Gross is correct; each Eligible_Refund is joined to order_items before
    aggregation, so its amount counts once per item row of its order.
    """
    eligible = _eligible_order_ids(snap)
    gross = sum(_gross_by_order(snap, eligible).values())
    item_count: dict[int, int] = defaultdict(int)
    for it in snap.order_items:
        item_count[it.order_id] += 1
    fanned = sum(total * item_count[oid] for oid, total in _refunds_by_order(snap, eligible).items())
    return gross - fanned


def discrepancy(snap: CaseSnapshot) -> int:
    """Reconciliation minus Dashboard_Figure, in Minor_Units."""
    return reference_computation(snap).net_sales_minor_units - dashboard_model(snap)

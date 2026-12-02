"""Pure invariant checks over a CaseSnapshot plus the results of the Case SQL.

No database access here. `check_invariants` returns a list of human-readable
violations (empty means all hold); `CaseInvariantError` carries them.

Distractor checks are counterfactual: each removes (or neutralises) one
Distractor category from the snapshot and requires the Python Discrepancy to be
unchanged (and, for NULL discounts, Gross_Sales too).
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from typing import Callable

from app.case.reference import (
    ELIGIBLE_ORDER_STATUS,
    ELIGIBLE_REFUND_STATUS,
    dashboard_model,
    discrepancy,
    reference_computation,
    refund_overcount,
    refund_overcount_by_order,
)
from app.case.snapshot import SEGMENTS, CaseSnapshot, OrderItem


class CaseInvariantError(RuntimeError):
    def __init__(self, violations: list[str]) -> None:
        self.violations = list(violations)
        super().__init__("Case invariants violated:\n- " + "\n- ".join(self.violations))


@dataclass(frozen=True)
class SqlResults:
    """Values returned by the Case SQL, run as lab_reference_ro (Minor_Units)."""
    dashboard_net: int
    dashboard_gross: int
    dashboard_refunds: int   # the fanned refund total
    reference_net: int
    reference_gross: int


# ---- counterfactual snapshots ------------------------------------------------
def _without_orders(snap: CaseSnapshot, drop: set[int]) -> CaseSnapshot:
    return replace(
        snap,
        orders=tuple(o for o in snap.orders if o.order_id not in drop),
        order_items=tuple(i for i in snap.order_items if i.order_id not in drop),
        refunds=tuple(r for r in snap.refunds if r.order_id not in drop),
    )


def _items_by_order(snap: CaseSnapshot) -> dict[int, list[OrderItem]]:
    out: dict[int, list[OrderItem]] = defaultdict(list)
    for i in snap.order_items:
        out[i.order_id].append(i)
    return out


def _elig_refund_count(snap: CaseSnapshot) -> dict[int, int]:
    out: dict[int, int] = defaultdict(int)
    for r in snap.refunds:
        if r.status == ELIGIBLE_REFUND_STATUS:
            out[r.order_id] += 1
    return out


def _drop_non_eligible_orders(s: CaseSnapshot) -> CaseSnapshot:
    return _without_orders(s, {o.order_id for o in s.orders if o.status != ELIGIBLE_ORDER_STATUS})


def _drop_non_eligible_refunds(s: CaseSnapshot) -> CaseSnapshot:
    return replace(s, refunds=tuple(r for r in s.refunds if r.status == ELIGIBLE_REFUND_STATUS))


def _zero_null_discounts(s: CaseSnapshot) -> CaseSnapshot:
    return replace(s, order_items=tuple(
        i if i.discount_minor_units is not None else replace(i, discount_minor_units=0)
        for i in s.order_items))


def _drop_refund_free_eligible(s: CaseSnapshot) -> CaseSnapshot:
    n = _elig_refund_count(s)
    return _without_orders(s, {o.order_id for o in s.orders
                               if o.status == ELIGIBLE_ORDER_STATUS and n[o.order_id] == 0})


def _drop_single_item_multi_refund(s: CaseSnapshot) -> CaseSnapshot:
    items, n = _items_by_order(s), _elig_refund_count(s)
    return _without_orders(s, {o.order_id for o in s.orders
                               if o.status == ELIGIBLE_ORDER_STATUS
                               and len(items[o.order_id]) == 1 and n[o.order_id] >= 2})


DISTRACTORS: dict[str, Callable[[CaseSnapshot], CaseSnapshot]] = {
    "non-eligible order statuses": _drop_non_eligible_orders,
    "non-eligible refund statuses": _drop_non_eligible_refunds,
    "NULL discounts": _zero_null_discounts,
    "refund-free eligible orders": _drop_refund_free_eligible,
    "single-item eligible orders with multiple refunds": _drop_single_item_multi_refund,
}


# ---- main check -------------------------------------------------------------
def check_invariants(snap: CaseSnapshot, sql: SqlResults) -> list[str]:
    v: list[str] = []

    items = _items_by_order(snap)
    order_seg = {c.customer_id: c.customer_segment for c in snap.customers}
    seg_of = {o.order_id: order_seg[o.customer_id] for o in snap.orders}
    elig = {o.order_id for o in snap.orders if o.status == ELIGIBLE_ORDER_STATUS}
    n_ref = _elig_refund_count(snap)

    # 2.4 every order has at least one item
    missing = sorted(o.order_id for o in snap.orders if not items.get(o.order_id))
    if missing:
        v.append(f"orders without an order item: {missing[:5]}")

    # 2.5 / 2.6 per-segment eligible and affected orders
    affected = {o for o in elig if len(items.get(o, ())) >= 2 and n_ref[o] >= 1}
    for s in SEGMENTS:
        if not any(seg_of[o] == s for o in elig):
            v.append(f"segment {s} has no Eligible_Order")
        if not any(seg_of[o] == s for o in affected):
            v.append(f"segment {s} has no Affected_Order")

    # 2.12 NULL and non-NULL discounts, including on Affected_Orders
    aff_items = [i for o in affected for i in items[o]]
    if not any(i.discount_minor_units is None for i in snap.order_items):
        v.append("no NULL discounts present")
    if not any(i.discount_minor_units is None for i in aff_items):
        v.append("no NULL discount on an Affected_Order")
    if not any(i.discount_minor_units is not None for i in aff_items):
        v.append("no non-NULL discount on an Affected_Order")

    # Affected_Order overcount rules (2.15)
    ref = reference_computation(snap)
    py_disc = discrepancy(snap)
    over = refund_overcount_by_order(snap)
    nonzero_affected = [o for o in over if o in affected]
    if len(nonzero_affected) < 2:
        v.append("fewer than two Affected_Orders with nonzero Refund_Overcount")
    if any(x == py_disc for x in over.values()):
        v.append("a single Affected_Order's overcount equals the whole Discrepancy")
    if py_disc <= 0:
        v.append(f"Discrepancy is not positive ({py_disc})")

    # 3.6 / 3.10 residual exactly zero: SQL-derived discrepancy vs sum of overcounts
    sql_disc = ref.net_sales_minor_units - sql.dashboard_net
    residual = sql_disc - refund_overcount(snap)
    if residual != 0:
        v.append(f"Discrepancy residual is {residual} (SQL discrepancy {sql_disc}, "
                 f"overcount sum {refund_overcount(snap)})")

    # 3.3 / 3.11 gross equality
    if sql.dashboard_gross != ref.gross_minor_units:
        v.append(f"Dashboard_Logic gross {sql.dashboard_gross} != reference gross {ref.gross_minor_units}")
    if sql.reference_gross != ref.gross_minor_units:
        v.append(f"reference SQL gross {sql.reference_gross} != reference gross {ref.gross_minor_units}")

    # 3.9 reference SQL equals Python; dashboard SQL equals the Python defect model
    if sql.reference_net != ref.net_sales_minor_units:
        v.append(f"reference SQL net {sql.reference_net} != Python net {ref.net_sales_minor_units}")
    if sql.dashboard_net != dashboard_model(snap):
        v.append(f"Dashboard_Logic net {sql.dashboard_net} != Python model {dashboard_model(snap)}")
    if sql.dashboard_gross - sql.dashboard_refunds != sql.dashboard_net:
        v.append("Dashboard_Logic gross minus refunds != its net figure")

    # 3.13 each Distractor contributes zero to the Discrepancy
    for name, transform in DISTRACTORS.items():
        cf = transform(snap)
        if discrepancy(cf) != py_disc:
            v.append(f"Distractor '{name}' changes the Discrepancy "
                     f"({py_disc} -> {discrepancy(cf)})")
    # 3.5 NULL discount treated as zero: gross unchanged too
    if reference_computation(_zero_null_discounts(snap)).gross_minor_units != ref.gross_minor_units:
        v.append("NULL discounts are not treated as zero in Gross_Sales")

    return v


def assert_invariants(snap: CaseSnapshot, sql: SqlResults) -> None:
    violations = check_invariants(snap, sql)
    if violations:
        raise CaseInvariantError(violations)


def sql_results_from_model(snap: CaseSnapshot) -> SqlResults:
    """What the SQL should return, derived from the Python models (for unit tests)."""
    ref = reference_computation(snap)
    dash = dashboard_model(snap)
    return SqlResults(dashboard_net=dash, dashboard_gross=ref.gross_minor_units,
                      dashboard_refunds=ref.gross_minor_units - dash,
                      reference_net=ref.net_sales_minor_units,
                      reference_gross=ref.gross_minor_units)

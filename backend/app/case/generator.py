"""Deterministic generator for the "Vanishing Ledger Cents" Dataset.

Every Requirement 2 edge case is constructed explicitly (per segment); the
seeded RNG only fills in realistic quantities, prices and filler orders.
Pure Python, no database. Money is integer cents (USD).
"""
from __future__ import annotations

import random
from collections import defaultdict
from dataclasses import dataclass

DEFAULT_SEED = 20240611

SEGMENTS = ("Consumer", "Business", "Wholesale")
ORDER_STATUSES = ("Completed", "Cancelled", "Pending", "Failed")
REFUND_STATUSES = ("Completed", "Pending", "Rejected", "Cancelled")

Rows = dict[str, list[dict]]


class _Builder:
    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)
        self.customers: list[dict] = []
        self.orders: list[dict] = []
        self.items: list[dict] = []
        self.refunds: list[dict] = []
        self._cust_by_seg: dict[str, list[int]] = defaultdict(list)

    def customer(self, segment: str) -> int:
        cid = len(self.customers) + 1
        self.customers.append({"customer_id": cid, "customer_segment": segment})
        self._cust_by_seg[segment].append(cid)
        return cid

    def pick_customer(self, segment: str) -> int:
        return self.rng.choice(self._cust_by_seg[segment])

    def order(self, segment: str, status: str, discounts: list[int | None],
              refunds: list[tuple[str, int]] = ()) -> int:
        """Create an order with len(discounts) items and the given refunds."""
        oid = len(self.orders) + 1
        self.orders.append({"order_id": oid, "customer_id": self.pick_customer(segment),
                            "status": status})
        for d in discounts:
            qty = self.rng.randint(1, 4)
            price = self.rng.randrange(499, 25_000, 1)
            if d is not None:
                d = min(d, qty * price)  # keep discount within line value
            self.items.append({"order_item_id": len(self.items) + 1, "order_id": oid,
                               "quantity": qty, "unit_price_minor_units": price,
                               "discount_minor_units": d})
        for st, amt in refunds:
            self.refunds.append({"refund_id": len(self.refunds) + 1, "order_id": oid,
                                 "status": st, "amount_minor_units": amt})
        return oid

    def amt(self, lo: int = 150, hi: int = 4000) -> int:
        return self.rng.randrange(lo, hi)


def generate_dataset(seed: int = DEFAULT_SEED) -> Rows:
    b = _Builder(seed)
    for seg in SEGMENTS:
        for _ in range(4):
            b.customer(seg)

    C = "Completed"
    for seg in SEGMENTS:
        # Affected orders (>=2 items, >=1 Completed refund), mixed NULL/non-NULL discounts.
        b.order(seg, C, [None, 200, None], [(C, b.amt())])                     # 3 items, 1 refund
        b.order(seg, C, [150, None], [(C, b.amt()), (C, b.amt())])             # multi-refund, 2 items
        b.order(seg, C, [None, None, 100, 50], [(C, b.amt()), ("Pending", b.amt())])
        # Refund-free multi-item eligible order.
        b.order(seg, C, [None, 75, None], [])
        # Single-item eligible order with multiple Completed refunds.
        b.order(seg, C, [None], [(C, b.amt()), (C, b.amt())])
        # Single-item eligible, no refund, non-NULL discount.
        b.order(seg, C, [120], [])
        # Non-eligible orders carrying refunds in every status (must be ignored).
        b.order(seg, "Cancelled", [None, 90], [(C, b.amt())])
        b.order(seg, "Pending", [None, None], [("Pending", b.amt())])
        b.order(seg, "Failed", [60], [("Rejected", b.amt())])
        # Eligible order with non-eligible refunds only.
        b.order(seg, C, [None, 40], [("Rejected", b.amt()), ("Cancelled", b.amt())])

    # Seeded filler for realism.
    for _ in range(60):
        seg = b.rng.choice(SEGMENTS)
        status = b.rng.choices(ORDER_STATUSES, weights=[7, 1, 1, 1])[0]
        n_items = b.rng.choice([1, 1, 2, 3, 4])
        discounts = [b.rng.choice([None, None, b.rng.randrange(0, 300)])
                     for _ in range(n_items)]
        refunds = []
        for _ in range(b.rng.choice([0, 0, 0, 1, 1, 2])):
            refunds.append((b.rng.choice(REFUND_STATUSES), b.amt()))
        b.order(seg, status, discounts, refunds)

    return {"customers": b.customers, "orders": b.orders,
            "order_items": b.items, "refunds": b.refunds}


@dataclass(frozen=True)
class SelfCheckResult:
    gross_minor_units: int
    refund_total_minor_units: int
    reconciliation_minor_units: int
    dashboard_figure_minor_units: int
    discrepancy_minor_units: int
    overcounts: dict[int, int]  # order_id -> Refund_Overcount (nonzero only)


class DatasetInvariantError(AssertionError):
    pass


def self_check(rows: Rows) -> SelfCheckResult:
    """Validate Requirement 2 conditions directly from rows; raise on violation."""
    def need(cond: bool, msg: str) -> None:
        if not cond:
            raise DatasetInvariantError(msg)

    seg_of_cust = {c["customer_id"]: c["customer_segment"] for c in rows["customers"]}
    need(all(s in SEGMENTS for s in seg_of_cust.values()), "2.2 bad/NULL segment")
    need(len(seg_of_cust) == len(rows["customers"]), "duplicate customer ids")
    order = {o["order_id"]: o for o in rows["orders"]}
    need(all(o["customer_id"] in seg_of_cust for o in order.values()), "orphan order")
    items_by: dict[int, list[dict]] = defaultdict(list)
    for it in rows["order_items"]:
        need(it["order_id"] in order, "orphan item")
        items_by[it["order_id"]].append(it)
    refunds_by: dict[int, list[dict]] = defaultdict(list)
    for r in rows["refunds"]:
        need(r["order_id"] in order, "orphan refund")
        refunds_by[r["order_id"]].append(r)

    # 2.3 integer money
    for it in rows["order_items"]:
        need(type(it["unit_price_minor_units"]) is int and type(it["quantity"]) is int,
             "2.3 non-int money")
        d = it["discount_minor_units"]
        need(d is None or (type(d) is int and d >= 0), "2.3/2.12 bad discount")
    need(all(type(r["amount_minor_units"]) is int for r in rows["refunds"]), "2.3")
    # 2.4
    need(all(oid in items_by for oid in order), "2.4 order without item")

    def eligible(oid: int) -> bool:
        return order[oid]["status"] == "Completed"

    def elig_refunds(oid: int) -> list[dict]:
        return [r for r in refunds_by.get(oid, []) if r["status"] == "Completed"]

    def seg(oid: int) -> str:
        return seg_of_cust[order[oid]["customer_id"]]

    affected = [oid for oid in order if eligible(oid)
                and len(items_by[oid]) >= 2 and elig_refunds(oid)]
    for s in SEGMENTS:
        need(any(eligible(o) and seg(o) == s for o in order), f"2.5 {s}")
        need(any(seg(o) == s for o in affected), f"2.6 {s}")
    need(any(len(elig_refunds(o)) >= 2 for o in affected), "2.7")
    need(any(eligible(o) and len(items_by[o]) >= 2 and not refunds_by.get(o)
             for o in order), "2.8")
    need(any(eligible(o) and len(items_by[o]) == 1 and len(elig_refunds(o)) >= 2
             for o in order), "2.9")
    need({o["status"] for o in order.values()} == set(ORDER_STATUSES), "2.10")
    need({r["status"] for r in rows["refunds"]} == set(REFUND_STATUSES), "2.11")
    need(any(it["discount_minor_units"] is None for it in rows["order_items"]), "2.12 null")
    need(any(it["discount_minor_units"] is not None for it in rows["order_items"]), "2.12")
    need(any(it["discount_minor_units"] is None for o in affected for it in items_by[o]),
         "2.12 NULL on affected")
    need(any(it["discount_minor_units"] is not None for o in affected for it in items_by[o]),
         "2.12 non-NULL on affected")
    # 2.13 row multiplication exists
    need(any(len(items_by[o]) >= 2 and len(refunds_by.get(o, [])) >= 1 for o in order),
         "2.13")

    gross = sum(it["quantity"] * it["unit_price_minor_units"]
                - (it["discount_minor_units"] or 0)
                for o in order if eligible(o) for it in items_by[o])
    refund_total = sum(r["amount_minor_units"] for o in order if eligible(o)
                       for r in elig_refunds(o))
    # Dashboard defect: each refund counted once per item row of its order.
    fanned = sum(len(items_by[o]) * sum(r["amount_minor_units"] for r in elig_refunds(o))
                 for o in order if eligible(o))
    overcounts = {o: (len(items_by[o]) - 1) * sum(r["amount_minor_units"]
                                                   for r in elig_refunds(o))
                  for o in order if eligible(o)}
    overcounts = {o: v for o, v in overcounts.items() if v}
    reconciliation = gross - refund_total
    dashboard = gross - fanned
    discrepancy = reconciliation - dashboard
    need(discrepancy == sum(overcounts.values()), "3.6 residual nonzero")
    need(discrepancy > 0, "discrepancy must be nonzero")
    # 2.15
    need(len([o for o in affected if o in overcounts]) >= 2, "2.15 <2 nonzero overcounts")
    need(all(v != discrepancy for v in overcounts.values()), "2.15 single equals total")
    return SelfCheckResult(gross, refund_total, reconciliation, dashboard,
                           discrepancy, overcounts)

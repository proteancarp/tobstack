"""Immutable, validated in-memory view of the case_data tables."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from app.case.money import require_minor_units

SEGMENTS: tuple[str, ...] = ("Consumer", "Business", "Wholesale")
ORDER_STATUSES = frozenset({"Completed", "Cancelled", "Pending", "Failed"})
REFUND_STATUSES = frozenset({"Completed", "Pending", "Rejected", "Cancelled"})


def _int(value: object, name: str) -> int:
    return require_minor_units(value, name)


@dataclass(frozen=True)
class Customer:
    customer_id: int
    customer_segment: str


@dataclass(frozen=True)
class Order:
    order_id: int
    customer_id: int
    status: str


@dataclass(frozen=True)
class OrderItem:
    order_item_id: int
    order_id: int
    quantity: int
    unit_price_minor_units: int
    discount_minor_units: int | None


@dataclass(frozen=True)
class Refund:
    refund_id: int
    order_id: int
    status: str
    amount_minor_units: int


@dataclass(frozen=True)
class CaseSnapshot:
    customers: tuple[Customer, ...]
    orders: tuple[Order, ...]
    order_items: tuple[OrderItem, ...]
    refunds: tuple[Refund, ...]

    @classmethod
    def from_rows(cls, rows: Mapping[str, Sequence[Mapping[str, Any]]]) -> "CaseSnapshot":
        customers = []
        for r in rows["customers"]:
            seg = r["customer_segment"]
            if seg not in SEGMENTS:
                raise ValueError(f"invalid customer_segment: {seg!r}")
            customers.append(Customer(_int(r["customer_id"], "customer_id"), seg))
        orders = []
        for r in rows["orders"]:
            if r["status"] not in ORDER_STATUSES:
                raise ValueError(f"invalid order status: {r['status']!r}")
            orders.append(Order(_int(r["order_id"], "order_id"), _int(r["customer_id"], "customer_id"), r["status"]))
        items = []
        for r in rows["order_items"]:
            disc = r["discount_minor_units"]
            if disc is not None:
                disc = _int(disc, "discount_minor_units")
            items.append(OrderItem(
                _int(r["order_item_id"], "order_item_id"),
                _int(r["order_id"], "order_id"),
                _int(r["quantity"], "quantity"),
                _int(r["unit_price_minor_units"], "unit_price_minor_units"),
                disc,
            ))
        refunds = []
        for r in rows["refunds"]:
            if r["status"] not in REFUND_STATUSES:
                raise ValueError(f"invalid refund status: {r['status']!r}")
            refunds.append(Refund(
                _int(r["refund_id"], "refund_id"),
                _int(r["order_id"], "order_id"),
                r["status"],
                _int(r["amount_minor_units"], "amount_minor_units"),
            ))
        snap = cls(tuple(customers), tuple(orders), tuple(items), tuple(refunds))
        snap._check_references()
        return snap

    def _check_references(self) -> None:
        cust_ids = {c.customer_id for c in self.customers}
        order_ids = {o.order_id for o in self.orders}
        for o in self.orders:
            if o.customer_id not in cust_ids:
                raise ValueError(f"order {o.order_id} references unknown customer {o.customer_id}")
        for i in self.order_items:
            if i.order_id not in order_ids:
                raise ValueError(f"order item {i.order_item_id} references unknown order {i.order_id}")
        for r in self.refunds:
            if r.order_id not in order_ids:
                raise ValueError(f"refund {r.refund_id} references unknown order {r.order_id}")

    def segment_of_order(self, order_id: int) -> str:
        cust = {c.customer_id: c.customer_segment for c in self.customers}
        for o in self.orders:
            if o.order_id == order_id:
                return cust[o.customer_id]
        raise KeyError(order_id)

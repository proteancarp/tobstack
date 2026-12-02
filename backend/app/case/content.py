"""Learner-facing Case content: brief text, business rules and schema descriptions.

Static, curated text. It never contains the Reconciliation or the Discrepancy
(Requirement 1.3). Column names, keys and nullability come from app.audit.schema so
the schema view cannot drift from the Auditor's metadata; only the SQL type names and
the prose live here.
"""
from __future__ import annotations

from dataclasses import dataclass

from app.audit.schema import CASE_COLUMNS, FOREIGN_KEYS, NULLABLE_COLUMNS, PRIMARY_KEYS

INCIDENT_TITLE = "Vanishing Ledger Cents"
INCIDENT_SUMMARY = (
    "The e-commerce dashboard reports a net sales figure for completed orders. "
    "Your job is to investigate where the figure comes from, using SQL against the "
    "Case data, and to find out why finance disagrees with it."
)
FINANCE_DISPUTE = (
    "Finance disputes the Dashboard_Figure. Their own books do not match "
    "it. They have not said by how much or why."
)
CURRENCY_NOTE = (
    "All monetary values are in USD and stored as integer cents (Minor_Units). "
    "For example, 12345 means $123.45."
)
BUSINESS_RULES: tuple[str, ...] = (
    "Eligible_Order: an order whose status is Completed. Orders with status Cancelled, "
    "Pending or Failed do not count toward net sales.",
    "Eligible_Refund: a refund whose status is Completed and that belongs to an "
    "Eligible_Order. Refunds with status Pending, Rejected or Cancelled are not deducted.",
    "Order_Item_Net_Amount = quantity x unit_price_minor_units - discount_minor_units, "
    "where a NULL discount_minor_units means no discount and is treated as zero.",
    "Gross_Sales = the sum of Order_Item_Net_Amount over all order items of Eligible_Orders.",
    "Refund_Total = the sum of the amounts of all Eligible_Refunds.",
    "Net_Sales = Gross_Sales - Refund_Total.",
)

TABLE_DESCRIPTIONS: dict[str, str] = {
    "customers": "One row per customer. Each customer belongs to exactly one segment.",
    "orders": "One row per order, placed by one customer. Every order has at least one order item.",
    "order_items": "One row per line item of an order, with quantity, unit price and an optional discount.",
    "refunds": "One row per refund issued against an order. An order can have several refunds.",
}

_SEGMENTS = "Consumer, Business or Wholesale"

COLUMN_TYPES: dict[tuple[str, str], str] = {
    ("customers", "customer_id"): "bigint",
    ("customers", "customer_segment"): "text",
    ("orders", "order_id"): "bigint",
    ("orders", "customer_id"): "bigint",
    ("orders", "status"): "text",
    ("order_items", "order_item_id"): "bigint",
    ("order_items", "order_id"): "bigint",
    ("order_items", "quantity"): "integer",
    ("order_items", "unit_price_minor_units"): "bigint",
    ("order_items", "discount_minor_units"): "bigint",
    ("refunds", "refund_id"): "bigint",
    ("refunds", "order_id"): "bigint",
    ("refunds", "status"): "text",
    ("refunds", "amount_minor_units"): "bigint",
}

COLUMN_DESCRIPTIONS: dict[tuple[str, str], str] = {
    ("customers", "customer_id"): "Unique customer identifier.",
    ("customers", "customer_segment"): f"The customer's segment. Allowed values: {_SEGMENTS}. Never NULL.",
    ("orders", "order_id"): "Unique order identifier.",
    ("orders", "customer_id"): "The customer who placed the order.",
    ("orders", "status"): (
        "Order status. Allowed values: Completed (eligible), Cancelled, Pending, Failed."),
    ("order_items", "order_item_id"): "Unique order item identifier.",
    ("order_items", "order_id"): "The order this item belongs to.",
    ("order_items", "quantity"): "Number of units, at least 1.",
    ("order_items", "unit_price_minor_units"): "Price of one unit in USD cents.",
    ("order_items", "discount_minor_units"): (
        "Discount on the whole line in USD cents. NULL means no discount recorded and is "
        "treated as zero; a NULL is not the same as an unknown amount."),
    ("refunds", "refund_id"): "Unique refund identifier.",
    ("refunds", "order_id"): "The order the refund was issued against.",
    ("refunds", "status"): (
        "Refund status. Allowed values: Completed (eligible), Pending, Rejected, Cancelled."),
    ("refunds", "amount_minor_units"): "Refunded amount in USD cents.",
}

# Fail at import if the prose or types drift from the Auditor's column metadata.
for _t, _cols in CASE_COLUMNS.items():
    assert _t in TABLE_DESCRIPTIONS
    for _c in _cols:
        assert (_t, _c) in COLUMN_TYPES and (_t, _c) in COLUMN_DESCRIPTIONS, (_t, _c)


@dataclass(frozen=True)
class ColumnInfo:
    name: str
    data_type: str
    nullable: bool
    is_primary_key: bool
    references: str | None
    description: str


@dataclass(frozen=True)
class TableInfo:
    name: str
    description: str
    columns: tuple[ColumnInfo, ...]


def schema_view() -> tuple[TableInfo, ...]:
    tables = []
    for table, cols in CASE_COLUMNS.items():
        infos = []
        for c in cols:
            fk = FOREIGN_KEYS.get((table, c))
            infos.append(ColumnInfo(
                name=c, data_type=COLUMN_TYPES[(table, c)],
                nullable=(table, c) in NULLABLE_COLUMNS,
                is_primary_key=PRIMARY_KEYS[table] == c,
                references=f"{fk[0]}.{fk[1]}" if fk else None,
                description=COLUMN_DESCRIPTIONS[(table, c)]))
        tables.append(TableInfo(table, TABLE_DESCRIPTIONS[table], tuple(infos)))
    return tuple(tables)


def format_usd(minor_units: int) -> str:
    sign = "-" if minor_units < 0 else ""
    dollars, cents = divmod(abs(minor_units), 100)
    return f"{sign}${dollars:,}.{cents:02d}"

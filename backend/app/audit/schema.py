"""Static metadata about the four Case tables used by the Auditor.

Columns, primary keys and foreign keys mirror the case_data DDL in design.md.
"""

from __future__ import annotations

CASE_COLUMNS: dict[str, tuple[str, ...]] = {
    "customers": ("customer_id", "customer_segment"),
    "orders": ("order_id", "customer_id", "status"),
    "order_items": (
        "order_item_id",
        "order_id",
        "quantity",
        "unit_price_minor_units",
        "discount_minor_units",
    ),
    "refunds": ("refund_id", "order_id", "status", "amount_minor_units"),
}

PRIMARY_KEYS: dict[str, str] = {
    "customers": "customer_id",
    "orders": "order_id",
    "order_items": "order_item_id",
    "refunds": "refund_id",
}

# (child table, child column) -> (parent table, parent column)
FOREIGN_KEYS: dict[tuple[str, str], tuple[str, str]] = {
    ("orders", "customer_id"): ("customers", "customer_id"),
    ("order_items", "order_id"): ("orders", "order_id"),
    ("refunds", "order_id"): ("orders", "order_id"),
}

NULLABLE_COLUMNS: frozenset[tuple[str, str]] = frozenset({("order_items", "discount_minor_units")})


def is_fk_pair(table_a: str, col_a: str, table_b: str, col_b: str) -> bool:
    """True when (a.col_a, b.col_b) is a declared FK/PK pair in either direction."""
    return FOREIGN_KEYS.get((table_a, col_a)) == (table_b, col_b) or FOREIGN_KEYS.get(
        (table_b, col_b)
    ) == (table_a, col_a)

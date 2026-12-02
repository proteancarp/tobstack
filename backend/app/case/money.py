"""Minor_Units helpers: all money is integer USD cents. bool and float are rejected."""

from __future__ import annotations


def require_minor_units(value: object, name: str = "value") -> int:
    """Return value if it is a true int (not bool, not float); else raise TypeError."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an integer number of cents, got {type(value).__name__}")
    return value


def discount_or_zero(discount: int | None) -> int:
    """NULL discount counts as zero (Requirement 3.5)."""
    if discount is None:
        return 0
    return require_minor_units(discount, "discount_minor_units")


def item_net_amount(quantity: int, unit_price_minor_units: int, discount_minor_units: int | None) -> int:
    """Order_Item_Net_Amount = quantity * unit price - COALESCE(discount, 0)."""
    q = require_minor_units(quantity, "quantity")
    p = require_minor_units(unit_price_minor_units, "unit_price_minor_units")
    return q * p - discount_or_zero(discount_minor_units)

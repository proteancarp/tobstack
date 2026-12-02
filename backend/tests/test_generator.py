import json

import pytest

from app.case.generator import (DatasetInvariantError, generate_dataset,
                                self_check)


def test_deterministic_for_same_seed():
    a = json.dumps(generate_dataset(7), sort_keys=True)
    b = json.dumps(generate_dataset(7), sort_keys=True)
    assert a == b
    assert json.dumps(generate_dataset(), sort_keys=True) == json.dumps(
        generate_dataset(), sort_keys=True)


@pytest.mark.parametrize("seed", [None, 1, 99, 12345])
def test_requirement_2_conditions_hold_for_any_seed(seed):
    rows = generate_dataset() if seed is None else generate_dataset(seed)
    res = self_check(rows)
    assert res.discrepancy_minor_units == sum(res.overcounts.values()) > 0
    assert len(res.overcounts) >= 2
    assert max(res.overcounts.values()) < res.discrepancy_minor_units
    assert res.reconciliation_minor_units - res.dashboard_figure_minor_units \
        == res.discrepancy_minor_units


def test_column_names_and_types():
    rows = generate_dataset()
    assert set(rows) == {"customers", "orders", "order_items", "refunds"}
    assert set(rows["order_items"][0]) == {
        "order_item_id", "order_id", "quantity", "unit_price_minor_units",
        "discount_minor_units"}
    assert all(type(r["amount_minor_units"]) is int for r in rows["refunds"])


def test_self_check_detects_violation():
    rows = generate_dataset()
    rows["order_items"] = [i for i in rows["order_items"] if i["order_id"] != 1]
    with pytest.raises(DatasetInvariantError):
        self_check(rows)

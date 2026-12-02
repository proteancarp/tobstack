import pytest
from hypothesis import given, strategies as st

from app.case.money import item_net_amount, require_minor_units
from app.case.reference import (
    dashboard_model, discrepancy, reference_computation, refund_overcount, refund_overcount_by_order,
)
from app.case.snapshot import CaseSnapshot


def snap():
    return CaseSnapshot.from_rows({
        "customers": [
            {"customer_id": 1, "customer_segment": "Consumer"},
            {"customer_id": 2, "customer_segment": "Business"},
        ],
        "orders": [
            {"order_id": 10, "customer_id": 1, "status": "Completed"},   # 3 items, refunds 100+50 (+pending 999)
            {"order_id": 11, "customer_id": 2, "status": "Completed"},   # 2 items, no refund
            {"order_id": 12, "customer_id": 2, "status": "Cancelled"},   # ignored
            {"order_id": 13, "customer_id": 1, "status": "Completed"},   # 1 item, 2 refunds
        ],
        "order_items": [
            {"order_item_id": 1, "order_id": 10, "quantity": 2, "unit_price_minor_units": 500, "discount_minor_units": 100},
            {"order_item_id": 2, "order_id": 10, "quantity": 1, "unit_price_minor_units": 300, "discount_minor_units": None},
            {"order_item_id": 3, "order_id": 10, "quantity": 1, "unit_price_minor_units": 200, "discount_minor_units": 0},
            {"order_item_id": 4, "order_id": 11, "quantity": 3, "unit_price_minor_units": 100, "discount_minor_units": None},
            {"order_item_id": 5, "order_id": 11, "quantity": 1, "unit_price_minor_units": 50, "discount_minor_units": 10},
            {"order_item_id": 6, "order_id": 12, "quantity": 1, "unit_price_minor_units": 7777, "discount_minor_units": None},
            {"order_item_id": 7, "order_id": 13, "quantity": 1, "unit_price_minor_units": 1000, "discount_minor_units": None},
        ],
        "refunds": [
            {"refund_id": 1, "order_id": 10, "status": "Completed", "amount_minor_units": 100},
            {"refund_id": 2, "order_id": 10, "status": "Completed", "amount_minor_units": 50},
            {"refund_id": 3, "order_id": 10, "status": "Pending", "amount_minor_units": 999},
            {"refund_id": 4, "order_id": 12, "status": "Completed", "amount_minor_units": 5000},
            {"refund_id": 5, "order_id": 13, "status": "Completed", "amount_minor_units": 20},
            {"refund_id": 6, "order_id": 13, "status": "Completed", "amount_minor_units": 30},
        ],
    })


def test_item_net_amount_null_discount_is_zero():
    assert item_net_amount(2, 500, None) == 1000
    assert item_net_amount(2, 500, 100) == 900


def test_money_rejects_bool_and_float():
    for bad in (True, 1.0, "5", None):
        with pytest.raises(TypeError):
            require_minor_units(bad)


def test_from_rows_rejects_float_money():
    with pytest.raises(TypeError):
        CaseSnapshot.from_rows({
            "customers": [{"customer_id": 1, "customer_segment": "Consumer"}],
            "orders": [{"order_id": 1, "customer_id": 1, "status": "Completed"}],
            "order_items": [{"order_item_id": 1, "order_id": 1, "quantity": 1,
                             "unit_price_minor_units": 1.5, "discount_minor_units": None}],
            "refunds": [],
        })


def test_reference_values():
    r = reference_computation(snap())
    # order10: 900+300+200=1400; order11: 300+40=340; order13: 1000 (order12 cancelled)
    assert r.gross_minor_units == 2740
    assert r.refund_total_minor_units == 200  # 150 + 50; pending and cancelled-order refunds excluded
    assert r.net_sales_minor_units == 2540
    assert r.per_segment_net_revenue == {"Consumer": 1400 - 150 + 1000 - 50, "Business": 340, "Wholesale": 0}
    assert sum(r.per_segment_net_revenue.values()) == r.net_sales_minor_units


def test_dashboard_model_and_overcount():
    s = snap()
    # fanned refunds: 150*3 + 50*1 = 500; gross 2740
    assert dashboard_model(s) == 2740 - 500
    assert refund_overcount_by_order(s) == {10: 300}
    assert refund_overcount(s) == 300
    assert discrepancy(s) == 300


@st.composite
def snapshots(draw):
    n_orders = draw(st.integers(1, 6))
    segs = ["Consumer", "Business", "Wholesale"]
    customers = [{"customer_id": i, "customer_segment": segs[i % 3]} for i in range(3)]
    orders, items, refunds = [], [], []
    for oid in range(1, n_orders + 1):
        orders.append({"order_id": oid, "customer_id": draw(st.integers(0, 2)),
                       "status": draw(st.sampled_from(["Completed", "Cancelled", "Pending", "Failed"]))})
        for _ in range(draw(st.integers(1, 4))):
            items.append({"order_item_id": len(items) + 1, "order_id": oid,
                          "quantity": draw(st.integers(1, 5)),
                          "unit_price_minor_units": draw(st.integers(0, 10_000)),
                          "discount_minor_units": draw(st.one_of(st.none(), st.integers(0, 50)))})
        for _ in range(draw(st.integers(0, 3))):
            refunds.append({"refund_id": len(refunds) + 1, "order_id": oid,
                            "status": draw(st.sampled_from(["Completed", "Pending", "Rejected", "Cancelled"])),
                            "amount_minor_units": draw(st.integers(0, 5_000))})
    return CaseSnapshot.from_rows({"customers": customers, "orders": orders,
                                   "order_items": items, "refunds": refunds})


@given(snapshots())
def test_discrepancy_equals_sum_of_overcounts(s):
    assert discrepancy(s) == refund_overcount(s)
    assert dashboard_model(s) == reference_computation(s).net_sales_minor_units - refund_overcount(s)

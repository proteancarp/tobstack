import pytest
from app.audit.registry import AuditContext, RuleStatus
from app.audit.rules_status import R2MissingRefundStatus, R3MissingOrderStatus
from app.audit.scope import analyze_query
from app.case.queries import DASHBOARD_LOGIC_SQL, REFERENCE_NET_SALES_SQL
from app.sql.validator import validate_sql


def run(rule, sql):
    v = validate_sql(sql)
    assert v.ok, v
    ctx = AuditContext(ast=v.ast, analysis=analyze_query(v.ast))
    return list(rule().evaluate(ctx))


def status(rule, sql):
    res = run(rule, sql)
    if any(r.status is RuleStatus.MATCH for r in res):
        return "match"
    if any(r.status is RuleStatus.INCONCLUSIVE for r in res):
        return "inconclusive"
    return "none"


R2, R3 = R2MissingRefundStatus, R3MissingOrderStatus

REFUND_BASE = (
    "SELECT SUM(r.amount_minor_units) FROM case_data.refunds r "
    "JOIN case_data.orders o ON o.order_id = r.order_id WHERE {w}"
)
ITEM_BASE = (
    "SELECT SUM(oi.quantity * oi.unit_price_minor_units) FROM case_data.order_items oi "
    "JOIN case_data.orders o ON o.order_id = oi.order_id WHERE {w}"
)


def test_real_queries_have_no_status_findings():
    for sql in (DASHBOARD_LOGIC_SQL, REFERENCE_NET_SALES_SQL):
        assert run(R2, sql) == []
        assert run(R3, sql) == []


@pytest.mark.parametrize(
    "where,r2,r3",
    [
        ("r.status = 'Completed' AND o.status = 'Completed'", "none", "none"),
        ("r.status IN ('Completed') AND o.status IN ('Completed')", "none", "none"),
        ("(r.status = 'Completed') AND (o.status = 'Completed') AND r.amount_minor_units > 0", "none", "none"),
        ("o.status = 'Completed'", "match", "none"),
        ("r.status = 'Completed'", "none", "match"),
        ("1 = 1", "match", "match"),
        ("r.status <> 'Cancelled' AND o.status <> 'Cancelled'", "match", "match"),
        ("r.status NOT IN ('Rejected') AND o.status IS NOT NULL", "match", "match"),
        ("r.status IN ('Completed','Pending') AND o.status IN ('Completed','Failed')", "match", "match"),
        ("r.status = 'Pending' AND o.status = 'Pending'", "match", "match"),
        ("o.status = 'Completed' AND r.status = o.status", "inconclusive", "none"),
        ("(r.status = 'Completed' OR r.status = 'Pending') AND o.status = 'Completed'", "inconclusive", "none"),
        ("NOT (r.status = 'Pending') AND (o.status = 'Completed' OR o.amount IS NULL)".replace(" OR o.amount IS NULL", " OR o.order_id = 1"), "inconclusive", "inconclusive"),
        ("LOWER(r.status) = 'completed' AND CAST(o.status AS text) = 'Completed'", "inconclusive", "inconclusive"),
        ("r.status LIKE 'Comp%' AND o.status LIKE 'Comp%'", "inconclusive", "inconclusive"),
        ("r.status = (SELECT MAX(status) FROM case_data.orders) AND o.status = 'Completed'", "inconclusive", "none"),
    ],
)
def test_refund_measure_where_classification(where, r2, r3):
    sql = REFUND_BASE.format(w=where)
    assert status(R2, sql) == r2
    assert status(R3, sql) == r3


def test_item_measure_only_r3():
    ok = ITEM_BASE.format(w="o.status = 'Completed'")
    assert status(R2, ok) == "none" and status(R3, ok) == "none"
    bad = ITEM_BASE.format(w="o.status <> 'Cancelled'")
    assert status(R2, bad) == "none" and status(R3, bad) == "match"


def test_wrong_relation_filter_does_not_satisfy():
    # refunds measure filtered only on order status for R2, and only on refund status for R3
    sql = REFUND_BASE.format(w="o.status = 'Completed'")
    assert status(R2, sql) == "match"
    sql = REFUND_BASE.format(w="r.status = 'Completed'")
    assert status(R3, sql) == "match"


def test_inner_join_on_satisfies():
    sql = (
        "SELECT SUM(r.amount_minor_units) FROM case_data.refunds r "
        "JOIN case_data.orders o ON o.order_id = r.order_id AND o.status = 'Completed' "
        "AND r.status = 'Completed'"
    )
    assert status(R2, sql) == "none" and status(R3, sql) == "none"


def test_left_join_on_null_supplying_side():
    ok = (
        "SELECT SUM(r.amount_minor_units) FROM case_data.orders o "
        "LEFT JOIN case_data.refunds r ON r.order_id = o.order_id AND r.status = 'Completed' "
        "WHERE o.status = 'Completed'"
    )
    assert status(R2, ok) == "none" and status(R3, ok) == "none"
    # order status only in LEFT JOIN ON of the preserved side: wrong place
    bad = (
        "SELECT SUM(r.amount_minor_units) FROM case_data.orders o "
        "LEFT JOIN case_data.refunds r ON r.order_id = o.order_id AND r.status = 'Completed' "
        "AND o.status = 'Completed'"
    )
    assert status(R2, bad) == "none"
    assert status(R3, bad) == "match"


def test_right_join_is_inconclusive():
    sql = (
        "SELECT SUM(r.amount_minor_units) FROM case_data.orders o "
        "RIGHT JOIN case_data.refunds r ON r.order_id = o.order_id AND r.status = 'Completed' "
        "AND o.status = 'Completed'"
    )
    assert status(R2, sql) == "inconclusive"
    assert status(R3, sql) == "inconclusive"


def test_conditional_aggregation_case():
    ok = (
        "SELECT SUM(CASE WHEN r.status = 'Completed' THEN r.amount_minor_units ELSE 0 END) "
        "FROM case_data.refunds r JOIN case_data.orders o ON o.order_id = r.order_id "
        "WHERE o.status = 'Completed'"
    )
    assert status(R2, ok) == "none"
    bad = ok.replace("= 'Completed' THEN", "<> 'Pending' THEN")
    assert status(R2, bad) == "match"
    odd_else = ok.replace("ELSE 0", "ELSE r.amount_minor_units")
    assert status(R2, odd_else) == "match"


def test_filter_clause():
    sql = (
        "SELECT SUM(r.amount_minor_units) FILTER (WHERE r.status = 'Completed') "
        "FROM case_data.refunds r JOIN case_data.orders o ON o.order_id = r.order_id "
        "WHERE o.status = 'Completed'"
    )
    assert status(R2, sql) == "none"


def test_no_orders_join_for_refund_measure_is_r3_finding():
    sql = "SELECT SUM(amount_minor_units) FROM case_data.refunds WHERE status = 'Completed'"
    assert status(R2, sql) == "none"
    assert status(R3, sql) == "match"


def test_semi_join_orders_satisfies_and_weak_semi_join_does_not():
    ok = (
        "SELECT SUM(r.amount_minor_units) FROM case_data.refunds r WHERE r.status = 'Completed' "
        "AND r.order_id IN (SELECT o.order_id FROM case_data.orders o WHERE o.status = 'Completed')"
    )
    assert status(R3, ok) == "none"
    weak = ok.replace("o.status = 'Completed'", "o.status <> 'Cancelled'")
    assert status(R3, weak) == "match"


def test_cte_feeding_aggregate():
    sql = (
        "WITH ok_orders AS (SELECT order_id FROM case_data.orders WHERE status = 'Completed'), "
        "ok_refunds AS (SELECT order_id, amount_minor_units FROM case_data.refunds WHERE status = 'Completed') "
        "SELECT SUM(r.amount_minor_units) FROM ok_refunds r JOIN ok_orders o ON o.order_id = r.order_id"
    )
    assert status(R2, sql) == "none"
    assert status(R3, sql) == "none"
    unfiltered = sql.replace("WHERE status = 'Completed') SELECT", "WHERE amount_minor_units > 0) SELECT")
    assert status(R2, unfiltered) == "match"


def test_aggregate_without_money_measure_ignored():
    assert run(R2, "SELECT COUNT(*) FROM case_data.refunds") == []
    assert run(R3, "SELECT SUM(customer_id) FROM case_data.orders") == []


def test_matched_part_and_determinism():
    sql = REFUND_BASE.format(w="1 = 1")
    a, b = run(R2, sql), run(R2, sql)
    assert a == b
    assert "amount_minor_units" in a[0].matched_part

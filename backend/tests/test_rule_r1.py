import sqlglot
from app.audit.registry import AuditContext, RuleStatus
from app.audit.rules_r1 import FanOutRule
from app.audit.scope import analyze_query
from app.case.queries import DASHBOARD_LOGIC_SQL, REFERENCE_NET_SALES_SQL


def run(sql: str):
    ast = sqlglot.parse_one(sql, read="postgres")
    return FanOutRule().evaluate(AuditContext(ast=ast, analysis=analyze_query(ast)))


def statuses(sql: str) -> set[RuleStatus]:
    return {r.status for r in run(sql)}


MATCH = {RuleStatus.MATCH}
INCONCLUSIVE = {RuleStatus.INCONCLUSIVE}
NONE: set = set()


def test_dashboard_logic_is_a_finding():
    results = run(DASHBOARD_LOGIC_SQL)
    assert [r.status for r in results] == [RuleStatus.MATCH]
    assert "SUM(r.amount_minor_units)" in results[0].matched_part
    assert "order_items" in results[0].reason and "refund" in results[0].reason


def test_reference_sql_has_no_r1():
    assert run(REFERENCE_NET_SALES_SQL) == []


def test_preaggregated_refunds_joined_to_order_items_is_a_finding():
    sql = """
    WITH rt AS (
        SELECT order_id, SUM(amount_minor_units) AS refunded
        FROM case_data.refunds GROUP BY order_id
    )
    SELECT SUM(rt.refunded)
    FROM case_data.order_items oi JOIN rt ON rt.order_id = oi.order_id
    """
    assert statuses(sql) == MATCH


def test_group_by_refund_id_does_not_repair_fan_out():
    sql = """
    SELECT r.refund_id, SUM(r.amount_minor_units)
    FROM case_data.refunds r JOIN case_data.order_items oi ON oi.order_id = r.order_id
    GROUP BY r.refund_id
    """
    assert statuses(sql) == MATCH


def test_refunds_orders_customers_is_safe():
    sql = """
    SELECT c.customer_segment, SUM(r.amount_minor_units)
    FROM case_data.refunds r
    JOIN case_data.orders o ON o.order_id = r.order_id
    JOIN case_data.customers c ON c.customer_id = o.customer_id
    GROUP BY c.customer_segment
    """
    assert run(sql) == []


def test_count_distinct_owner_key_is_safe():
    sql = """
    SELECT COUNT(DISTINCT o.order_id)
    FROM case_data.orders o JOIN case_data.order_items oi ON oi.order_id = o.order_id
    """
    assert run(sql) == []


def test_count_star_over_orders_join_items_is_a_finding():
    sql = """
    SELECT COUNT(*) FROM case_data.orders o
    JOIN case_data.order_items oi ON oi.order_id = o.order_id
    """
    assert statuses(sql) == MATCH


def test_per_order_aggregates_combined_at_order_grain_are_safe():
    sql = """
    WITH rt AS (SELECT order_id, SUM(amount_minor_units) AS refunded
                FROM case_data.refunds GROUP BY order_id)
    SELECT SUM(rt.refunded) FROM case_data.orders o JOIN rt ON rt.order_id = o.order_id
    """
    assert run(sql) == []


def test_min_max_are_ignored():
    sql = """
    SELECT MAX(r.amount_minor_units)
    FROM case_data.refunds r JOIN case_data.order_items oi ON oi.order_id = r.order_id
    """
    assert run(sql) == []


def test_window_function_is_inconclusive():
    sql = """
    SELECT SUM(amount_minor_units) OVER (PARTITION BY order_id) FROM case_data.refunds
    """
    assert statuses(sql) == INCONCLUSIVE


def test_lateral_is_inconclusive():
    sql = """
    SELECT SUM(x.total) FROM case_data.orders o
    CROSS JOIN LATERAL (SELECT SUM(r.amount_minor_units) AS total
                        FROM case_data.refunds r WHERE r.order_id = o.order_id) x
    """
    assert RuleStatus.INCONCLUSIVE in statuses(sql)


def test_union_is_inconclusive():
    sql = """
    SELECT SUM(amount_minor_units) FROM case_data.refunds
    UNION ALL
    SELECT SUM(unit_price_minor_units) FROM case_data.order_items
    """
    assert statuses(sql) == INCONCLUSIVE


def test_non_key_join_is_inconclusive():
    sql = """
    SELECT SUM(r.amount_minor_units)
    FROM case_data.refunds r
    JOIN case_data.order_items oi ON r.amount_minor_units = oi.unit_price_minor_units
    """
    assert statuses(sql) == INCONCLUSIVE


def test_sum_distinct_is_inconclusive():
    sql = """
    SELECT SUM(DISTINCT r.amount_minor_units)
    FROM case_data.refunds r JOIN case_data.order_items oi ON oi.order_id = r.order_id
    """
    assert statuses(sql) == INCONCLUSIVE


def test_unsafe_join_wins_over_inconclusive_construct():
    sql = """
    SELECT SUM(r.amount_minor_units) OVER ()
    FROM case_data.refunds r JOIN case_data.order_items oi ON oi.order_id = r.order_id
    """
    assert statuses(sql) == MATCH


def test_registered_and_deterministic():
    from app.audit import audit_text

    a = audit_text(DASHBOARD_LOGIC_SQL)
    assert any(f.rule_id == "R1" for f in a.findings)
    assert a == audit_text(DASHBOARD_LOGIC_SQL)
    assert not any(f.rule_id == "R1" for f in audit_text(REFERENCE_NET_SALES_SQL).findings)

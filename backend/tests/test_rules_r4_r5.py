import pytest
from app.audit import AuditOutcome, audit_text
from app.case.queries import DASHBOARD_LOGIC_SQL, REFERENCE_NET_SALES_SQL


def run(sql: str, rule: str):
    r = audit_text(sql)
    findings = [f for f in r.findings if f.rule_id == rule]
    return findings, rule in r.inconclusive_rules, r


# ---------------------------------------------------------------- R4

R4_POSITIVE = [
    "SELECT SUM(quantity * unit_price_minor_units - discount_minor_units) FROM case_data.order_items",
    "SELECT quantity * unit_price_minor_units - discount_minor_units AS n FROM case_data.order_items",
    "SELECT SUM(unit_price_minor_units) - SUM(discount_minor_units) FROM case_data.order_items",
    "SELECT SUM(unit_price_minor_units - NULLIF(discount_minor_units, 0)) FROM case_data.order_items",
    "SELECT SUM((unit_price_minor_units - discount_minor_units) * quantity) FROM case_data.order_items",
    "WITH x AS (SELECT quantity AS q, discount_minor_units AS d FROM case_data.order_items) "
    "SELECT q - d FROM x",
    "SELECT SUM(CASE WHEN quantity > 1 THEN unit_price_minor_units - discount_minor_units END) "
    "FROM case_data.order_items",
]

R4_NEGATIVE = [
    "SELECT SUM(quantity * unit_price_minor_units - COALESCE(discount_minor_units, 0)) "
    "FROM case_data.order_items",
    "SELECT SUM(discount_minor_units) FROM case_data.order_items",
    "SELECT discount_minor_units FROM case_data.order_items",
    "SELECT order_item_id FROM case_data.order_items WHERE discount_minor_units IS NULL",
    "SELECT order_item_id FROM case_data.order_items WHERE discount_minor_units > 100",
    "SELECT SUM(CASE WHEN discount_minor_units IS NULL THEN unit_price_minor_units "
    "ELSE unit_price_minor_units - discount_minor_units END) FROM case_data.order_items",
    "SELECT COALESCE(SUM(discount_minor_units), 0) - 5 FROM case_data.order_items",
    "SELECT COUNT(discount_minor_units) + 1 FROM case_data.order_items",
    "SELECT SUM(quantity * unit_price_minor_units) FROM case_data.order_items",
    "SELECT unit_price_minor_units - 1 FROM case_data.order_items",
]


@pytest.mark.parametrize("sql", R4_POSITIVE)
def test_r4_fires(sql):
    findings, _, r = run(sql, "R4")
    assert findings, sql
    assert r.outcome is AuditOutcome.FINDINGS
    assert all(f.matched_part for f in findings)


@pytest.mark.parametrize("sql", R4_NEGATIVE)
def test_r4_does_not_fire(sql):
    findings, inc, _ = run(sql, "R4")
    assert not findings and not inc, sql


def test_r4_inconclusive_through_opaque_function():
    sql = "SELECT ABS(discount_minor_units) * 2 FROM case_data.order_items"
    findings, inc, r = run(sql, "R4")
    assert not findings and inc
    assert r.outcome is AuditOutcome.INCONCLUSIVE


def test_r4_matched_part_is_arithmetic_expression():
    findings, _, _ = run(R4_POSITIVE[1], "R4")
    assert "discount_minor_units" in findings[0].matched_part
    assert "quantity" in findings[0].matched_part


# ---------------------------------------------------------------- R5

R5_POSITIVE = [
    # INNER JOIN, grouped by order
    "SELECT o.order_id, SUM(r.amount_minor_units) FROM case_data.orders o "
    "JOIN case_data.refunds r ON r.order_id = o.order_id GROUP BY o.order_id",
    # explicit INNER JOIN, grouped by customer
    "SELECT o.customer_id, COUNT(*) FROM case_data.orders o "
    "INNER JOIN case_data.refunds r ON r.order_id = o.order_id GROUP BY o.customer_id",
    # comma join
    "SELECT o.order_id, SUM(r.amount_minor_units) FROM case_data.orders o, case_data.refunds r "
    "WHERE r.order_id = o.order_id GROUP BY o.order_id",
    # ungrouped order-level total that also measures non-refund data
    "SELECT SUM(oi.quantity * oi.unit_price_minor_units) FROM case_data.order_items oi "
    "JOIN case_data.orders o ON o.order_id = oi.order_id "
    "JOIN case_data.refunds r ON r.order_id = o.order_id",
    # refunds is the driving table and orders is inner joined
    "SELECT o.order_id, SUM(r.amount_minor_units) FROM case_data.refunds r "
    "JOIN case_data.orders o ON o.order_id = r.order_id GROUP BY o.order_id",
    # grouped by customer segment's customer via customers join
    "SELECT c.customer_segment, COUNT(DISTINCT o.order_id) FROM case_data.customers c "
    "JOIN case_data.orders o ON o.customer_id = c.customer_id "
    "JOIN case_data.refunds r ON r.order_id = o.order_id GROUP BY c.customer_segment",
]

R5_NEGATIVE = [
    "SELECT o.order_id, COALESCE(SUM(r.amount_minor_units), 0) FROM case_data.orders o "
    "LEFT JOIN case_data.refunds r ON r.order_id = o.order_id GROUP BY o.order_id",
    "SELECT SUM(r.amount_minor_units) FROM case_data.refunds r "
    "JOIN case_data.orders o ON o.order_id = r.order_id WHERE o.status = 'Completed'",
    "SELECT SUM(amount_minor_units) FROM case_data.refunds",
    "SELECT o.order_id, COUNT(*) FROM case_data.orders o GROUP BY o.order_id",
    "SELECT o.order_id FROM case_data.orders o JOIN case_data.refunds r ON r.order_id = o.order_id",
    "WITH rt AS (SELECT order_id, SUM(amount_minor_units) AS t FROM case_data.refunds "
    "GROUP BY order_id) SELECT o.order_id, COALESCE(rt.t, 0) FROM case_data.orders o "
    "LEFT JOIN rt ON rt.order_id = o.order_id",
    "SELECT r.status, SUM(r.amount_minor_units) FROM case_data.refunds r "
    "JOIN case_data.orders o ON o.order_id = r.order_id GROUP BY r.status",
]


@pytest.mark.parametrize("sql", R5_POSITIVE)
def test_r5_fires(sql):
    findings, _, r = run(sql, "R5")
    assert findings, sql
    assert r.outcome is AuditOutcome.FINDINGS


@pytest.mark.parametrize("sql", R5_NEGATIVE)
def test_r5_does_not_fire(sql):
    findings, inc, _ = run(sql, "R5")
    assert not findings and not inc, sql


def test_r5_inconclusive_when_grouping_unresolvable():
    sql = (
        "SELECT SUM(r.amount_minor_units) FROM case_data.orders o "
        "JOIN case_data.refunds r ON r.order_id = o.order_id GROUP BY o.order_id + 0"
    )
    findings, inc, _ = run(sql, "R5")
    assert not findings and inc


# ---------------------------------------------------------------- Case SQL


@pytest.mark.parametrize("sql", [DASHBOARD_LOGIC_SQL, REFERENCE_NET_SALES_SQL])
def test_case_queries_have_no_r4_or_r5(sql):
    r = audit_text(sql)
    assert not [f for f in r.findings if f.rule_id in ("R4", "R5")]
    assert not {"R4", "R5"} & set(r.inconclusive_rules)


def test_deterministic():
    sql = R5_POSITIVE[0]
    assert audit_text(sql) == audit_text(sql)

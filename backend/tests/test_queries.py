import pytest
import sqlglot
from app.case.queries import DASHBOARD_LOGIC_SQL, REFERENCE_NET_SALES_SQL
from sqlglot import exp

CASE_TABLES = {"customers", "orders", "order_items", "refunds"}


@pytest.mark.parametrize("sql", [DASHBOARD_LOGIC_SQL, REFERENCE_NET_SALES_SQL])
def test_query_parses_and_uses_only_case_data_tables(sql):
    statements = sqlglot.parse(sql, read="postgres")
    assert len(statements) == 1
    cte_names = {c.alias for c in statements[0].find_all(exp.CTE)}
    tables = [t for t in statements[0].find_all(exp.Table) if t.name not in cte_names]
    assert tables
    for t in tables:
        assert t.db == "case_data"
        assert t.name in CASE_TABLES


@pytest.mark.parametrize("sql", [DASHBOARD_LOGIC_SQL, REFERENCE_NET_SALES_SQL])
def test_query_returns_single_net_sales_column(sql):
    select = sqlglot.parse_one(sql, read="postgres")
    assert [e.alias for e in select.expressions] == ["net_sales_minor_units"]

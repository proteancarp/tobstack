import pytest

from app.case.queries import DASHBOARD_LOGIC_SQL, REFERENCE_NET_SALES_SQL
from app.sql.validator import MESSAGES, RejectionCategory as C, validate_sql


@pytest.mark.parametrize("sql", [DASHBOARD_LOGIC_SQL, REFERENCE_NET_SALES_SQL])
def test_case_queries_accepted_with_ast(sql):
    r = validate_sql(sql)
    assert r.ok and r.ast is not None and r.category is None


@pytest.mark.parametrize(
    "sql",
    [
        "select * from orders",
        "select o.status, count(*) from case_data.orders o group by 1;",
        "with x as (select * from refunds) select * from x",
        "select order_id from orders union select order_id from refunds",
        "select coalesce(discount_minor_units, 0)::bigint from order_items",
    ],
)
def test_valid_selects_accepted(sql):
    assert validate_sql(sql).ok


@pytest.mark.parametrize(
    "sql,cat",
    [
        ("insert into orders values (1)", C.DATA_MODIFICATION),
        ("update orders set status='x'", C.DATA_MODIFICATION),
        ("delete from orders", C.DATA_MODIFICATION),
        ("with x as (insert into orders values (1) returning 1) select * from x", C.DATA_MODIFICATION),
        ("select * from orders for update", C.DATA_MODIFICATION),
        ("drop table orders", C.SCHEMA_CHANGE),
        ("create table t as select 1", C.SCHEMA_CHANGE),
        ("grant select on orders to public", C.PERMISSION_CHANGE),
        ("begin", C.TRANSACTION_OR_SESSION_CONTROL),
        ("set role postgres", C.TRANSACTION_OR_SESSION_CONTROL),
        ("copy orders to program 'ls'", C.FILESYSTEM_ACCESS),
        ("select pg_read_file('/etc/passwd')", C.FILESYSTEM_ACCESS),
        ("select dblink('a','b')", C.EXTERNAL_OR_NETWORK_DATA_ACCESS),
        ("select pg_sleep(10)", C.SIDE_EFFECTING_FUNCTION),
        ("select pg_catalog.set_config('a','b',false)", C.SIDE_EFFECTING_FUNCTION),
        ("call p()", C.SIDE_EFFECTING_FUNCTION),
        ("select * from app.sessions", C.NON_CASE_DATA_ACCESS),
        ("select * from pg_catalog.pg_tables", C.NON_CASE_DATA_ACCESS),
        ("select * from pg_roles", C.NON_CASE_DATA_ACCESS),
        ("select * from generate_series(1,3)", C.NON_CASE_DATA_ACCESS),
        ("select 1; select 2", C.MULTIPLE_STATEMENTS),
        ("select 1; drop table orders", C.MULTIPLE_STATEMENTS),
        ("select from from", C.UNPARSEABLE),
        ("", C.UNPARSEABLE),
    ],
)
def test_rejections(sql, cat):
    r = validate_sql(sql)
    assert not r.ok and r.category == cat and r.ast is None
    assert r.message == MESSAGES[cat]


def test_over_length_rejected_without_parsing():
    r = validate_sql("select 1" + " " * 50, max_chars=10)
    assert r.category == C.QUERY_TOO_LONG


def test_messages_do_not_echo_input():
    r = validate_sql("select * from secret_table_xyz")
    assert "secret_table_xyz" not in r.message

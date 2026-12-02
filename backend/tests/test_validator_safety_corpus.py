"""Deterministic SQL safety corpus for the Safe-Subset Validator.

Requirements 4.3, 4.4, 4.5, 14.2: every prohibited category is rejected before
execution with the right category; valid read-only queries are accepted.
"""

import pytest
from app.sql.validator import MESSAGES, validate_sql
from app.sql.validator import RejectionCategory as C

REJECTED = [
    # data modification
    ("insert into orders (order_id) values (1)", C.DATA_MODIFICATION),
    ("INSERT INTO case_data.refunds SELECT * FROM refunds", C.DATA_MODIFICATION),
    ("UpDaTe orders SET status = 'Completed'", C.DATA_MODIFICATION),
    ("/* hi */ delete from orders -- bye", C.DATA_MODIFICATION),
    ('delete from "orders"', C.DATA_MODIFICATION),
    ("truncate orders", C.DATA_MODIFICATION),
    ("select * from orders for update", C.DATA_MODIFICATION),
    ("select * from orders for share", C.DATA_MODIFICATION),
    ("select * into newtable from orders", C.DATA_MODIFICATION),
    ("lock table orders", C.DATA_MODIFICATION),
    # writable CTEs
    ("with x as (insert into orders (order_id) values (1) returning order_id) select * from x", C.DATA_MODIFICATION),
    ("with x as (update orders set status='x' returning *) select * from x", C.DATA_MODIFICATION),
    ("with x as (delete from orders returning *) select * from x", C.DATA_MODIFICATION),
    ("select * from (select 1) s where exists (with d as (delete from orders returning 1) select 1 from d)", C.DATA_MODIFICATION),
    # schema change
    ("DROP TABLE orders", C.SCHEMA_CHANGE),
    ("drop table if exists case_data.orders cascade", C.SCHEMA_CHANGE),
    ("create table t (a int)", C.SCHEMA_CHANGE),
    ("create table t as select * from orders", C.SCHEMA_CHANGE),
    ("create view v as select 1", C.SCHEMA_CHANGE),
    ("create extension dblink", C.SCHEMA_CHANGE),
    ("alter table orders add column x int", C.SCHEMA_CHANGE),
    ("comment on table orders is 'x'", C.SCHEMA_CHANGE),
    ("vacuum orders", C.SCHEMA_CHANGE),
    # permission change
    ("grant select on orders to public", C.PERMISSION_CHANGE),
    ("GRANT ALL ON ALL TABLES IN SCHEMA case_data TO lab_learner_ro", C.PERMISSION_CHANGE),
    ("revoke select on orders from public", C.PERMISSION_CHANGE),
    # transaction / session control
    ("begin", C.TRANSACTION_OR_SESSION_CONTROL),
    ("start transaction", C.TRANSACTION_OR_SESSION_CONTROL),
    ("commit", C.TRANSACTION_OR_SESSION_CONTROL),
    ("rollback", C.TRANSACTION_OR_SESSION_CONTROL),
    ("set role postgres", C.TRANSACTION_OR_SESSION_CONTROL),
    ("set search_path to app", C.TRANSACTION_OR_SESSION_CONTROL),
    ("set session authorization postgres", C.TRANSACTION_OR_SESSION_CONTROL),
    ("reset all", C.TRANSACTION_OR_SESSION_CONTROL),
    ("show all", C.TRANSACTION_OR_SESSION_CONTROL),
    ("discard all", C.TRANSACTION_OR_SESSION_CONTROL),
    ("listen chan", C.TRANSACTION_OR_SESSION_CONTROL),
    ("notify chan, 'x'", C.TRANSACTION_OR_SESSION_CONTROL),
    ("prepare p as select 1", C.TRANSACTION_OR_SESSION_CONTROL),
    # filesystem access
    ("copy orders to program 'ls'", C.FILESYSTEM_ACCESS),
    ("COPY orders TO '/tmp/x'", C.FILESYSTEM_ACCESS),
    ("copy orders from '/etc/passwd'", C.FILESYSTEM_ACCESS),
    ("select pg_read_file('/etc/passwd')", C.FILESYSTEM_ACCESS),
    ("select pg_read_binary_file('/etc/passwd')", C.FILESYSTEM_ACCESS),
    ("select lo_import('/etc/passwd')", C.FILESYSTEM_ACCESS),
    ("select lo_export(1, '/tmp/x')", C.FILESYSTEM_ACCESS),
    ("select * from orders where order_id = (select length(pg_read_file('x')))", C.FILESYSTEM_ACCESS),
    # external / network
    ("select dblink('host=x', 'select 1')", C.EXTERNAL_OR_NETWORK_DATA_ACCESS),
    ("select * from dblink('host=x', 'select 1') as t(a int)", C.NON_CASE_DATA_ACCESS),
    ("select dblink_connect('host=x')", C.EXTERNAL_OR_NETWORK_DATA_ACCESS),
    # side-effecting functions / procedures
    ("select pg_sleep(10)", C.SIDE_EFFECTING_FUNCTION),
    ("select set_config('search_path', 'app', false)", C.SIDE_EFFECTING_FUNCTION),
    ("select pg_catalog.set_config('a','b',false)", C.SIDE_EFFECTING_FUNCTION),
    ("select pg_terminate_backend(1)", C.SIDE_EFFECTING_FUNCTION),
    ("select nextval('s')", C.SIDE_EFFECTING_FUNCTION),
    ("select pg_advisory_lock(1)", C.SIDE_EFFECTING_FUNCTION),
    ("select * from orders where order_id in (select pg_sleep(1)::int)", C.SIDE_EFFECTING_FUNCTION),
    ("select count(*) from (select pg_sleep(1) from orders) s", C.SIDE_EFFECTING_FUNCTION),
    ("with x as (select pg_sleep(1) as s) select * from x", C.SIDE_EFFECTING_FUNCTION),
    ("call p()", C.SIDE_EFFECTING_FUNCTION),
    ("do $$ begin perform 1; end $$", C.SIDE_EFFECTING_FUNCTION),
    ("execute p", C.SIDE_EFFECTING_FUNCTION),
    # non-Case data / system metadata
    ("select * from app.sessions", C.NON_CASE_DATA_ACCESS),
    ("select * from pg_catalog.pg_tables", C.NON_CASE_DATA_ACCESS),
    ("select * from pg_tables", C.NON_CASE_DATA_ACCESS),
    ("select * from pg_roles", C.NON_CASE_DATA_ACCESS),
    ("select * from pg_shadow", C.NON_CASE_DATA_ACCESS),
    ("select * from information_schema.tables", C.NON_CASE_DATA_ACCESS),
    ('select * from "information_schema"."columns"', C.NON_CASE_DATA_ACCESS),
    ('select * from "pg_catalog"."pg_authid"', C.NON_CASE_DATA_ACCESS),
    ("select * from public.orders", C.NON_CASE_DATA_ACCESS),
    ("select * from case_data.pg_class", C.NON_CASE_DATA_ACCESS),
    ("select * from otherdb.case_data.orders", C.NON_CASE_DATA_ACCESS),
    ("select * from generate_series(1, 3)", C.NON_CASE_DATA_ACCESS),
    ("select * from orders o join pg_catalog.pg_class c on true", C.NON_CASE_DATA_ACCESS),
    ("select * from nonexistent_table", C.NON_CASE_DATA_ACCESS),
    ("select * from orders where order_id in (select oid from pg_class)", C.NON_CASE_DATA_ACCESS),
    # multiple statements
    ("select 1; select 2", C.MULTIPLE_STATEMENTS),
    ("select * from orders; drop table orders", C.MULTIPLE_STATEMENTS),
    ("select 1;; select 2", C.MULTIPLE_STATEMENTS),
    ("select 1; -- comment\n delete from orders", C.MULTIPLE_STATEMENTS),
    ("select * from orders;\nselect * from refunds;", C.MULTIPLE_STATEMENTS),
    # unparseable
    ("select from from", C.UNPARSEABLE),
    ("", C.UNPARSEABLE),
    ("   ", C.UNPARSEABLE),
    ("-- only a comment", C.UNPARSEABLE),
]

ACCEPTED = [
    "select * from orders",
    "SELECT * FROM case_data.orders",
    'select * from "orders"',
    "select * from customers c join orders o on o.customer_id = c.customer_id",
    "select * from /* c */ refunds -- trailing",
    "select o.status, count(*) from orders o group by 1;",
    "with x as (select * from refunds) select * from x",
    "with a as (select * from orders), b as (select * from a) select count(*) from b",
    "select order_id from orders union all select order_id from refunds",
    "select coalesce(discount_minor_units, 0)::bigint from order_items",
    "select sum(quantity * unit_price_minor_units) from order_items",
    "select * from orders where status = 'a; b'",
    "select 'drop table orders; select 1' as s",
    "select * from orders where status = 'x' -- ; delete from orders",
    "select status from orders where order_id in (select order_id from refunds)",
    "select case when status = 'Completed' then 1 else 0 end from orders",
    "select order_id, row_number() over (partition by status order by order_id) from orders",
    "select * from orders order by 1 limit 10 offset 5",
]


@pytest.mark.parametrize("sql,cat", REJECTED)
def test_prohibited_rejected_with_category(sql, cat):
    r = validate_sql(sql)
    assert not r.ok
    assert r.category == cat
    assert r.ast is None
    assert r.message == MESSAGES[cat]


@pytest.mark.parametrize("sql", ACCEPTED)
def test_valid_read_only_accepted(sql):
    r = validate_sql(sql)
    assert r.ok, r.category
    assert r.ast is not None and r.message is None


def test_over_length_rejected():
    r = validate_sql("select 1", max_chars=5)
    assert r.category == C.QUERY_TOO_LONG and r.message == MESSAGES[C.QUERY_TOO_LONG]
    # boundary: exactly max_chars is allowed
    assert validate_sql("select 1", max_chars=8).ok
    # default cap
    assert validate_sql("select 1 " + " " * 20_000).category == C.QUERY_TOO_LONG


@pytest.mark.parametrize("sql,_cat", REJECTED)
def test_messages_never_echo_sql(sql, _cat):
    r = validate_sql(sql)
    if sql.strip():
        assert sql.strip() not in r.message
    for token in ("pg_read_file", "dblink", "pg_sleep", "information_schema", "app.sessions", "nonexistent_table"):
        assert token not in r.message

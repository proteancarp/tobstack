"""Requirement 2/3 dataset invariants, asserted with independent SQL against the seeded database.

**Validates: Requirements 2.1-2.15, 3.6, 3.10, 3.11, 3.13, 14.3, 14.4, 14.5**
"""
from __future__ import annotations

import psycopg
import pytest
from app.case.check import (
    DASHBOARD_COMPONENTS_SQL,
    REFERENCE_COMPONENTS_SQL,
    load_snapshot_and_sql,
)
from app.case.generator import DEFAULT_SEED, generate_dataset
from app.case.queries import DASHBOARD_LOGIC_SQL, REFERENCE_NET_SALES_SQL
from app.case.reference import (
    dashboard_model,
    discrepancy,
    reference_computation,
    refund_overcount,
    refund_overcount_by_order,
)
from app.case.seed import seed_if_empty
from app.case.snapshot import CaseSnapshot

ELIGIBLE = "Completed"


@pytest.fixture(scope="module")
def seeded(lab_db):
    seed_if_empty(lab_db.url("lab_migrator"))
    return lab_db


@pytest.fixture(scope="module")
def conn(seeded):
    with seeded.connect("lab_reference_ro") as c:
        yield c


@pytest.fixture(scope="module")
def snap(conn) -> CaseSnapshot:
    return load_snapshot_and_sql(conn)[0]


def one(conn, sql, *args):
    return conn.execute(sql, args).fetchone()[0]


# ---- Requirement 2 -------------------------------------------------------
def test_req_2_1_four_tables_populated(conn):
    for t in ("customers", "orders", "order_items", "refunds"):
        assert one(conn, f"SELECT count(*) FROM case_data.{t}") > 0


def test_req_2_2_every_customer_has_one_valid_segment(conn):
    assert one(conn, "SELECT count(*) FROM case_data.customers WHERE customer_segment IS NULL") == 0
    assert one(conn, "SELECT count(*) FROM case_data.customers WHERE customer_segment "
                     "NOT IN ('Consumer','Business','Wholesale')") == 0
    segs = {r[0] for r in conn.execute("SELECT DISTINCT customer_segment FROM case_data.customers")}
    assert segs == {"Consumer", "Business", "Wholesale"}


def test_req_2_3_money_is_integer_minor_units(conn):
    cols = dict(conn.execute(
        "SELECT table_name || '.' || column_name, data_type FROM information_schema.columns "
        "WHERE table_schema='case_data' AND column_name LIKE '%minor_units'").fetchall())
    assert cols, "no monetary columns found"
    assert all(t in ("integer", "bigint", "smallint") for t in cols.values()), cols


def test_req_2_4_every_order_has_item(conn):
    assert one(conn, "SELECT count(*) FROM case_data.orders o WHERE NOT EXISTS "
                     "(SELECT 1 FROM case_data.order_items i WHERE i.order_id = o.order_id)") == 0


def test_req_2_5_eligible_order_in_every_segment(conn):
    rows = conn.execute(
        "SELECT c.customer_segment FROM case_data.orders o JOIN case_data.customers c USING (customer_id) "
        "WHERE o.status = %s GROUP BY 1", (ELIGIBLE,)).fetchall()
    assert {r[0] for r in rows} == {"Consumer", "Business", "Wholesale"}


AFFECTED_SQL = """
SELECT o.order_id, c.customer_segment, count(DISTINCT i.order_item_id) AS items,
       (SELECT count(*) FROM case_data.refunds r WHERE r.order_id = o.order_id AND r.status = 'Completed') AS refs
FROM case_data.orders o JOIN case_data.customers c USING (customer_id)
JOIN case_data.order_items i ON i.order_id = o.order_id
WHERE o.status = 'Completed'
GROUP BY o.order_id, c.customer_segment
"""


def test_req_2_6_affected_order_in_every_segment(conn):
    rows = conn.execute(f"SELECT customer_segment FROM ({AFFECTED_SQL}) a WHERE items >= 2 AND refs >= 1").fetchall()
    assert {r[0] for r in rows} == {"Consumer", "Business", "Wholesale"}


def test_req_2_7_affected_order_with_multiple_refunds(conn):
    assert one(conn, f"SELECT count(*) FROM ({AFFECTED_SQL}) a WHERE items >= 2 AND refs >= 2") >= 1


def test_req_2_8_multi_item_eligible_order_without_refund(conn):
    assert one(conn, f"SELECT count(*) FROM ({AFFECTED_SQL}) a WHERE items >= 2 AND refs = 0") >= 1


def test_req_2_9_single_item_order_with_multiple_eligible_refunds(conn):
    assert one(conn, f"SELECT count(*) FROM ({AFFECTED_SQL}) a WHERE items = 1 AND refs >= 2") >= 1


def test_req_2_10_every_order_status_present(conn):
    got = {r[0] for r in conn.execute("SELECT DISTINCT status FROM case_data.orders")}
    assert got == {"Completed", "Cancelled", "Pending", "Failed"}


def test_req_2_11_every_refund_status_present(conn):
    got = {r[0] for r in conn.execute("SELECT DISTINCT status FROM case_data.refunds")}
    assert got == {"Completed", "Pending", "Rejected", "Cancelled"}


def test_req_2_12_null_and_non_null_discounts_including_affected_orders(conn):
    assert one(conn, "SELECT count(*) FROM case_data.order_items WHERE discount_minor_units IS NULL") >= 1
    assert one(conn, "SELECT count(*) FROM case_data.order_items WHERE discount_minor_units IS NOT NULL") >= 1
    affected = f"SELECT order_id FROM ({AFFECTED_SQL}) a WHERE items >= 2 AND refs >= 1"
    for cond in ("IS NULL", "IS NOT NULL"):
        assert one(conn, f"SELECT count(*) FROM case_data.order_items WHERE discount_minor_units {cond} "
                         f"AND order_id IN ({affected})") >= 1, cond


def test_req_2_13_unconstrained_join_multiplies_rows(conn):
    joined = one(conn, "SELECT count(*) FROM case_data.orders o JOIN case_data.order_items i USING (order_id) "
                       "JOIN case_data.refunds r USING (order_id)")
    refunds_with_orders = one(conn, "SELECT count(*) FROM case_data.refunds")
    assert joined > refunds_with_orders


def test_req_2_14_dataset_unchangeable_by_learner_role(seeded):
    with seeded.connect("lab_learner_ro") as c:
        for stmt in ("INSERT INTO case_data.customers VALUES (999999, 'Consumer')",
                     "UPDATE case_data.orders SET status = 'Failed'",
                     "DELETE FROM case_data.refunds",
                     "TRUNCATE case_data.order_items"):
            with pytest.raises(psycopg.errors.Error):
                c.execute(stmt)


def test_req_2_14_dataset_identical_to_deterministic_seed(conn, snap):
    expected = CaseSnapshot.from_rows(generate_dataset(DEFAULT_SEED))
    assert snap == expected
    assert generate_dataset(DEFAULT_SEED) == generate_dataset(DEFAULT_SEED)


def test_req_2_14_reseeding_is_noop(seeded, conn):
    before = one(conn, "SELECT count(*) FROM case_data.order_items")
    assert seed_if_empty(seeded.url("lab_migrator")) is False
    assert one(conn, "SELECT count(*) FROM case_data.order_items") == before


def test_req_2_15_two_affected_orders_none_equals_discrepancy(snap):
    per_order = refund_overcount_by_order(snap)
    nonzero = [v for v in per_order.values() if v != 0]
    assert len(nonzero) >= 2
    assert all(v != discrepancy(snap) for v in nonzero)


# ---- Requirement 3 -------------------------------------------------------
OVERCOUNT_SQL = """
SELECT coalesce(sum((n.items - 1) * r.total), 0) FROM (
  SELECT o.order_id, count(*) AS items FROM case_data.orders o
  JOIN case_data.order_items i USING (order_id) WHERE o.status = 'Completed' GROUP BY o.order_id) n
JOIN (SELECT order_id, sum(amount_minor_units) AS total FROM case_data.refunds
      WHERE status = 'Completed' GROUP BY order_id) r USING (order_id)
"""


def test_req_3_6_discrepancy_formula_residual_zero(conn, snap):
    dash = one(conn, DASHBOARD_LOGIC_SQL)
    ref = one(conn, REFERENCE_NET_SALES_SQL)
    sql_formula = one(conn, OVERCOUNT_SQL)
    assert ref - dash - sql_formula == 0
    assert discrepancy(snap) == refund_overcount(snap) == sql_formula
    assert sql_formula > 0


def test_req_3_11_dashboard_gross_equals_reference_gross(conn, snap):
    d = conn.execute(DASHBOARD_COMPONENTS_SQL).fetchone()
    r = conn.execute(REFERENCE_COMPONENTS_SQL).fetchone()
    assert d[0] == r[0] == reference_computation(snap).gross_minor_units
    # independent gross: NULL discount counted as zero
    assert d[0] == one(conn, "SELECT sum(i.quantity * i.unit_price_minor_units - coalesce(i.discount_minor_units, 0)) "
                             "FROM case_data.order_items i JOIN case_data.orders o USING (order_id) "
                             "WHERE o.status = 'Completed'")


# ---- Distractors contribute zero (3.13, 14.5) ------------------------------
def _with(snap, orders=None, items=None, refunds=None):
    return CaseSnapshot(snap.customers, tuple(orders if orders is not None else snap.orders),
                        tuple(items if items is not None else snap.order_items),
                        tuple(refunds if refunds is not None else snap.refunds))


def test_distractor_non_eligible_order_statuses_contribute_zero(snap):
    base = discrepancy(snap)
    # Remove every non-eligible order with its dependents: discrepancy unchanged.
    keep = {o.order_id for o in snap.orders if o.status == ELIGIBLE}
    reduced = _with(snap, [o for o in snap.orders if o.order_id in keep],
                    [i for i in snap.order_items if i.order_id in keep],
                    [r for r in snap.refunds if r.order_id in keep])
    assert discrepancy(reduced) == base
    assert len(reduced.orders) < len(snap.orders)


def test_distractor_non_eligible_refund_statuses_contribute_zero(snap):
    base = discrepancy(snap)
    reduced = _with(snap, refunds=[r for r in snap.refunds if r.status == ELIGIBLE])
    assert discrepancy(reduced) == base
    assert len(reduced.refunds) < len(snap.refunds)


def test_distractor_null_discount_contributes_zero(snap):
    from dataclasses import replace
    base = discrepancy(snap)
    zeroed = [replace(i, discount_minor_units=0) if i.discount_minor_units is None else i
              for i in snap.order_items]
    other = _with(snap, items=zeroed)
    assert discrepancy(other) == base
    assert reference_computation(other).gross_minor_units == reference_computation(snap).gross_minor_units


def test_distractor_orders_without_refunds_contribute_zero(snap):
    base = discrepancy(snap)
    refunded = {r.order_id for r in snap.refunds if r.status == ELIGIBLE}
    reduced_ids = {o.order_id for o in snap.orders
                   if o.status != ELIGIBLE or o.order_id in refunded}
    reduced = _with(snap, [o for o in snap.orders if o.order_id in reduced_ids],
                    [i for i in snap.order_items if i.order_id in reduced_ids],
                    [r for r in snap.refunds if r.order_id in reduced_ids])
    assert discrepancy(reduced) == base
    assert len(reduced.orders) < len(snap.orders)


def test_distractor_single_item_multi_refund_orders_contribute_zero(snap):
    counts: dict[int, int] = {}
    for i in snap.order_items:
        counts[i.order_id] = counts.get(i.order_id, 0) + 1
    overcounts = refund_overcount_by_order(snap)
    singles = {oid for oid, n in counts.items() if n == 1}
    assert singles & {r.order_id for r in snap.refunds if r.status == ELIGIBLE}
    assert not (singles & set(overcounts))
    assert dashboard_model(snap) + discrepancy(snap) == reference_computation(snap).net_sales_minor_units

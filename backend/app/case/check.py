"""Database-backed Case verification. Used at API startup and as a CI command:

    DB_URL_REFERENCE_RO=postgresql://... python -m app.case.check

Everything runs as lab_reference_ro in one read-only REPEATABLE READ transaction.

Gross-equality choice: rather than a separate hand-copied gross query, the gross and
fanned-refund components are obtained by running the literal DASHBOARD_LOGIC_SQL
text with only its final SELECT replaced (`_components_sql`). The CTEs under test
are therefore exactly the ones the learner-facing figure comes from. The reference
SQL's gross is obtained the same way.
"""
from __future__ import annotations

import os
import sys

import psycopg
from psycopg.rows import dict_row

from app.case.invariants import CaseInvariantError, SqlResults, assert_invariants
from app.case.queries import DASHBOARD_LOGIC_SQL, REFERENCE_NET_SALES_SQL
from app.case.reference import discrepancy, reference_computation
from app.case.reveal import RevealedFigures, load_figures, load_segment_reference
from app.case.snapshot import CaseSnapshot

_PK = {"customers": "customer_id", "orders": "order_id",
       "order_items": "order_item_id", "refunds": "refund_id"}

_DASH_FINAL = "SELECT gross.gross_minor_units - fanned_refunds.refund_minor_units AS net_sales_minor_units"
_REF_FINAL = "SELECT gross.gross_minor_units - refunds_total.refund_minor_units AS net_sales_minor_units"


def _components_sql(sql: str, final_select: str, replacement: str) -> str:
    head, sep, _ = sql.partition(final_select)
    if not sep:
        raise CaseInvariantError(["case SQL no longer matches the expected final SELECT"])
    return head + replacement


DASHBOARD_COMPONENTS_SQL = _components_sql(
    DASHBOARD_LOGIC_SQL, _DASH_FINAL,
    "SELECT gross.gross_minor_units AS gross, fanned_refunds.refund_minor_units AS refunds "
    "FROM gross CROSS JOIN fanned_refunds")
REFERENCE_COMPONENTS_SQL = _components_sql(
    REFERENCE_NET_SALES_SQL, _REF_FINAL,
    "SELECT gross.gross_minor_units AS gross, refunds_total.refund_minor_units AS refunds "
    "FROM gross CROSS JOIN refunds_total")


def load_snapshot_and_sql(conn: psycopg.Connection) -> tuple[CaseSnapshot, SqlResults]:
    with conn.transaction():
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        with conn.cursor(row_factory=dict_row) as cur:
            rows = {}
            for table, pk in _PK.items():
                cur.execute(f"SELECT * FROM case_data.{table} ORDER BY {pk}")  # fixed identifiers
                rows[table] = cur.fetchall()
            cur.execute(DASHBOARD_LOGIC_SQL)
            dash_net = cur.fetchone()["net_sales_minor_units"]
            cur.execute(DASHBOARD_COMPONENTS_SQL)
            d = cur.fetchone()
            cur.execute(REFERENCE_NET_SALES_SQL)
            ref_net = cur.fetchone()["net_sales_minor_units"]
            cur.execute(REFERENCE_COMPONENTS_SQL)
            r = cur.fetchone()
    snap = CaseSnapshot.from_rows(rows)
    return snap, SqlResults(dashboard_net=dash_net, dashboard_gross=d["gross"],
                            dashboard_refunds=d["refunds"], reference_net=ref_net,
                            reference_gross=r["gross"])


def _verify(conninfo: str) -> tuple[RevealedFigures, dict[str, int]]:
    with psycopg.connect(conninfo) as conn:
        snap, sql = load_snapshot_and_sql(conn)
    if not snap.orders:
        raise CaseInvariantError(["case_data is empty (seed has not run)"])
    assert_invariants(snap, sql)
    ref = reference_computation(snap)
    figures = RevealedFigures(
        reconciliation_minor_units=ref.net_sales_minor_units,
        discrepancy_minor_units=discrepancy(snap))
    return figures, dict(ref.per_segment_net_revenue)


def verify_case(conninfo: str) -> RevealedFigures:
    """Run every invariant; raise CaseInvariantError on violation. Does not touch the cache."""
    return _verify(conninfo)[0]


def verify_and_cache(conninfo: str) -> RevealedFigures:
    """Verify, then load the reveal and transfer-reference caches. Untouched on failure."""
    figures, per_segment = _verify(conninfo)
    load_figures(figures)
    load_segment_reference(per_segment)
    return figures


def main() -> int:
    url = os.environ.get("DB_URL_REFERENCE_RO")
    if not url:
        print("DB_URL_REFERENCE_RO is required", file=sys.stderr)
        return 2
    try:
        verify_case(url)
    except CaseInvariantError as exc:
        print(exc, file=sys.stderr)
        return 1
    print("case invariants OK")  # never print the figures
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

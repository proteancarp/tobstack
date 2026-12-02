"""The Dashboard_Figure (the defective figure the learner sees in the brief).

Computed lazily by running the fixed Dashboard_Logic SQL as lab_reference_ro and
cached on the app. This module never reads or returns the Reconciliation or the
Discrepancy.
"""
from __future__ import annotations

from psycopg_pool import AsyncConnectionPool

from app.case.queries import DASHBOARD_LOGIC_SQL


async def load_dashboard_figure(reference_pool: AsyncConnectionPool) -> int:
    async with reference_pool.connection() as conn:
        await conn.execute("SET TRANSACTION READ ONLY")
        cur = await conn.execute(DASHBOARD_LOGIC_SQL)
        row = await cur.fetchone()
        await conn.rollback()
    assert row is not None
    return int(row[0])

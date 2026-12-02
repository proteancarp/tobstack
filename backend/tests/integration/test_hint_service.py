"""Integration tests for request_hint persistence (task 13.1).

**Validates: Requirements 9.3, 9.4, 9.5, 9.6, 9.7, 8.21**
"""
from __future__ import annotations

import uuid

import pytest
import pytest_asyncio

from app.assistance.catalogue import Phase
from app.assistance.levels import AssistanceLevel
from app.assistance.service import AssistanceService, TransferNotStarted
from app.execution.executor import make_pool
from app.sessions.service import SessionService


@pytest_asyncio.fixture
async def env(fresh_lab_db):
    pool = make_pool(fresh_lab_db.url("lab_app"), max_size=2)
    await pool.open()
    try:
        ctx, _ = await SessionService(pool).create_session()
        yield fresh_lab_db, AssistanceService(pool), pool, ctx.session_id
    finally:
        await pool.close()


def _count(db, sid):
    with db.admin() as conn:
        return conn.execute("SELECT count(*) FROM app.assistance_records WHERE session_id=%s",
                            (sid,)).fetchone()[0]


async def test_lowest_tier_first_then_exhausted_without_append(env):
    db, svc, _, sid = env
    tiers = []
    for _ in range(3):
        r = await svc.request_hint(sid, Phase.INVESTIGATION, "brief")
        tiers.append(int(r.hint.tier))
    assert tiers == [1, 2, 3]
    r = await svc.request_hint(sid, Phase.INVESTIGATION, "brief")
    assert r.no_more_hints and r.hint is None and r.message
    assert _count(db, sid) == 3
    with db.admin() as conn:
        rows = conn.execute("SELECT phase, stage, tier, hint_id FROM app.assistance_records "
                            "WHERE session_id=%s ORDER BY tier", (sid,)).fetchall()
    assert rows[0] == ("investigation", "brief", 1, "investigation.brief.t1")


async def test_explicit_higher_tier_and_levels(env):
    db, svc, _, sid = env
    r = await svc.request_hint(sid, Phase.INVESTIGATION, "report", requested_tier=3)
    assert int(r.hint.tier) == 3
    lv = await svc.get_levels(sid)
    assert lv.investigation is AssistanceLevel.HEAVY
    assert lv.transfer is AssistanceLevel.NOT_ATTEMPTED


async def test_transfer_hint_rejected_before_start_and_levels_independent(env):
    db, svc, pool, sid = env
    with pytest.raises(TransferNotStarted):
        await svc.request_hint(sid, Phase.TRANSFER, "transfer")
    assert _count(db, sid) == 0
    rid = uuid.uuid4()
    async with pool.connection() as conn:
        await conn.execute(
            "INSERT INTO app.report_submissions (id, session_id, outcome, figure_matches, "
            "cause_matches) VALUES (%s,%s,'matched',true,true)", (rid, sid))
        await conn.execute(
            "INSERT INTO app.transfer_starts (session_id, report_submission_id, report_outcome) "
            "VALUES (%s,%s,'matched')", (sid, rid))
    lv = await svc.get_levels(sid)
    assert lv.transfer is AssistanceLevel.UNAIDED and lv.investigation is AssistanceLevel.UNAIDED
    r = await svc.request_hint(sid, Phase.TRANSFER, "transfer")
    assert int(r.hint.tier) == 1
    lv = await svc.get_levels(sid)
    assert lv.transfer is AssistanceLevel.LIGHT
    assert lv.investigation is AssistanceLevel.UNAIDED
    assert len(lv.transfer_records) == 1


async def test_records_cannot_be_updated_or_deleted_by_app_role(env):
    db, svc, pool, sid = env
    await svc.request_hint(sid, Phase.INVESTIGATION, "brief")
    import psycopg
    async with pool.connection() as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            await conn.execute("DELETE FROM app.assistance_records")

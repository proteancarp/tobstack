"""Integration smoke test for the report service (task 16.1).

**Validates: Requirements 10.1, 10.2, 10.5, 10.6, 10.7, 10.10, 10.12**
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
import pytest_asyncio

from app.case import reveal
from app.execution.executor import make_pool
from app.execution.repository import NewExecutionRecord, insert_execution_record
from app.reasoning.service import ReasoningService
from app.report.export import render_text
from app.report.models import DISTRACTOR_IDS, ROOT_CAUSE_ID, EvidenceRef, ReportSubmission
from app.report.service import ReportService
from app.sessions.service import SessionService

RECON, DISC = 123456, 789


@pytest_asyncio.fixture
async def env(fresh_lab_db):
    reveal.load_figures(reveal.RevealedFigures(RECON, DISC))
    pool = make_pool(fresh_lab_db.url("lab_app"), max_size=2)
    await pool.open()
    try:
        ctx, _ = await SessionService(pool).create_session()
        yield fresh_lab_db, pool, ctx.session_id
    finally:
        reveal.clear_figures()
        await pool.close()


async def _record(pool, sid):
    rid = uuid.uuid4()
    async with pool.connection() as conn, conn.transaction():
        await insert_execution_record(conn, NewExecutionRecord(
            rid, sid, "investigation", "SELECT 1", datetime.now(timezone.utc), "success", 1, 1,
            False, 1, None, ["x"], [[1]], "Findings", None,
            [{"rule_id": "R1", "matched_part": "j", "reason": "fan-out"}], [], None))
    return rid


def _sub(rid, cause=ROOT_CAUSE_ID, figure=RECON):
    return ReportSubmission(cause, "why", figure, [EvidenceRef(rid, "s")],
                            {d: EvidenceRef(rid, "n") for d in DISTRACTOR_IDS})


def _count(db, sid):
    with db.admin() as c:
        return c.execute("SELECT count(*) FROM app.report_submissions WHERE session_id=%s",
                         (sid,)).fetchone()[0]


async def test_incomplete_mismatch_then_match(env):
    db, pool, sid = env
    svc = ReportService(pool)
    rid = await _record(pool, sid)
    # incomplete: no hypothesis; still recorded
    r = await svc.submit_report(sid, _sub(rid))
    assert r.report.outcome == "rejected_incomplete"
    assert [m.code for m in r.missing_items] == ["hypothesis"]
    assert r.revealed is None and _count(db, sid) == 1

    await ReasoningService(pool).create_hypothesis(sid, "c", "r", "Low")
    r = await svc.submit_report(sid, _sub(rid, figure=1))
    assert r.report.outcome == "figure_mismatch"
    assert r.revealed is None and len(r.hypotheses) == 1
    assert str(RECON) not in render_text(r) and str(DISC) not in render_text(r)
    assert r.evidence[0].audit_findings[0]["rule_id"] == "R1"
    assert r.assistance.transfer_level == "Not_Attempted"

    r = await svc.submit_report(sid, _sub(rid, cause="null_discount", figure=1))
    assert r.report.outcome == "both_mismatch"

    r = await svc.submit_report(sid, _sub(rid))
    assert r.report.outcome == "matched"
    assert (r.revealed.reconciliation_minor_units, r.revealed.discrepancy_minor_units) == (RECON, DISC)
    assert f"Reconciliation: {RECON} cents" in render_text(r)
    assert _count(db, sid) == 4


async def test_foreign_record_is_404_and_not_recorded(env):
    from app.sessions.repository_base import NotFoundError
    db, pool, sid = env
    with pytest.raises(NotFoundError):
        await ReportService(pool).submit_report(sid, _sub(uuid.uuid4()))
    assert _count(db, sid) == 0

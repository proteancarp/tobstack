"""Report comparison integration tests (task 16.2).

**Validates: Requirements 10.1, 10.2, 10.5, 10.6, 10.7, 10.10, 11.1, 13.5, 14.6, 14.9**
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

import psycopg
import pytest
import pytest_asyncio
from app.case import reveal
from app.execution.executor import make_pool
from app.execution.repository import NewExecutionRecord, insert_execution_record
from app.reasoning.service import ReasoningService
from app.report.export import render_text
from app.report.models import (
    CAUSE_LABELS,
    DISTRACTOR_IDS,
    ROOT_CAUSE_ID,
    EvidenceRef,
    ReportSubmission,
)
from app.report.service import ReportService
from app.sessions.service import SessionService

# Distinctive values so substring scans cannot hit timestamps or other incidental digits.
RECON, DISC = 98765431, 4242417


def _formats(cents: int) -> list[str]:
    d = f"{cents // 100}.{cents % 100:02d}"
    grouped = f"{cents // 100:,}.{cents % 100:02d}"
    return [str(cents), d, grouped]


def _assert_no_figures(text: str, own_figure: int | None = None) -> None:
    # The learner's own submitted figure is echoed back (and, per 10.6, confirmed as matching),
    # so it is excluded from the scan; everything else must be absent.
    secrets = reveal.forbidden_figures()
    assert secrets >= {RECON, DISC}
    for v in secrets - {own_figure}:
        for s in _formats(v):
            assert s not in text, s


@pytest_asyncio.fixture
async def env(fresh_lab_db):
    reveal.load_figures(reveal.RevealedFigures(RECON, DISC))
    pool = make_pool(fresh_lab_db.url("lab_app"), max_size=2)
    await pool.open()
    try:
        ctx, _ = await SessionService(pool).create_session()
        await ReasoningService(pool).create_hypothesis(ctx.session_id, "c", "r", "Low")
        yield fresh_lab_db, pool, ctx.session_id
    finally:
        reveal.clear_figures()
        await pool.close()


async def _record(pool, sid, rows=None):
    rid = uuid.uuid4()
    async with pool.connection() as conn, conn.transaction():
        await insert_execution_record(conn, NewExecutionRecord(
            rid, sid, "investigation", "SELECT 1", datetime.now(UTC), "success", 1, 1,
            False, 1, None, ["x"], rows or [[1]], "No_Findings", None, [], [], None))
    return rid


def _sub(rid, cause=ROOT_CAUSE_ID, figure=RECON):
    return ReportSubmission(cause, "why", figure, [EvidenceRef(rid, "s")],
                            {d: EvidenceRef(rid, "n") for d in DISTRACTOR_IDS})


def _rows(db, sid):
    with db.admin() as c:
        return c.execute("SELECT id, outcome FROM app.report_submissions WHERE session_id=%s "
                         "ORDER BY submitted_at, id", (sid,)).fetchall()


async def test_each_outcome_is_stored_once_and_mismatches_reveal_nothing(env):
    db, pool, sid = env
    svc = ReportService(pool)
    rid = await _record(pool, sid)
    cases = [
        (_sub(rid, figure=RECON + 1), "figure_mismatch"),
        (_sub(rid, cause="null_discount"), "cause_mismatch"),
        (_sub(rid, cause="null_discount", figure=RECON + 1), "both_mismatch"),
        (ReportSubmission(ROOT_CAUSE_ID, "", None, [], {}), "rejected_incomplete"),
    ]
    for n, (sub, outcome) in enumerate(cases, start=1):
        r = await svc.submit_report(sid, sub)
        assert r.report.outcome == outcome and r.revealed is None
        for text in (render_text(r), repr(r.message), repr(r.missing_items)):
            _assert_no_figures(text, sub.corrected_figure_minor_units)
        if outcome in ("cause_mismatch", "both_mismatch"):
            text = render_text(r)
            assert ROOT_CAUSE_ID not in text and CAUSE_LABELS[ROOT_CAUSE_ID] not in text
        assert len(_rows(db, sid)) == n
    assert [o for _, o in _rows(db, sid)] == [o for _, o in cases]

    r = await svc.submit_report(sid, _sub(rid))
    assert r.report.outcome == "matched"
    assert (r.revealed.reconciliation_minor_units, r.revealed.discrepancy_minor_units) == (
        RECON, DISC)
    text = render_text(r)
    assert f"Reconciliation: {RECON} cents" in text and f"Discrepancy: {DISC} cents" in text
    assert len(_rows(db, sid)) == 5


async def test_lab_app_cannot_update_or_delete_submissions(env):
    db, pool, sid = env
    r = await ReportService(pool).submit_report(sid, _sub(await _record(pool, sid), figure=1))
    with psycopg.connect(db.url("lab_app"), autocommit=True) as c:
        for sql in ("UPDATE app.report_submissions SET outcome='matched' WHERE id=%s",
                    "DELETE FROM app.report_submissions WHERE id=%s"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(sql, (r.report.id,))
    assert _rows(db, sid)[0][1] == "figure_mismatch"


async def test_query_returning_reconciliation_does_not_complete_report(env):
    db, pool, sid = env
    rid = await _record(pool, sid, rows=[[RECON]])
    sub = ReportSubmission(None, None, RECON, [EvidenceRef(rid, "found it")], {})
    r = await ReportService(pool).submit_report(sid, sub)
    assert r.report.outcome == "rejected_incomplete"
    codes = {m.code for m in r.missing_items}
    assert {"selected_cause", "explanation"} <= codes
    assert {f"distractor:{d}" for d in DISTRACTOR_IDS} <= codes
    assert r.revealed is None


def _start_transfer(db, sid, report_id, outcome):
    with psycopg.connect(db.url("lab_app"), autocommit=True) as c:
        c.execute("INSERT INTO app.transfer_starts (session_id, report_submission_id, "
                  "report_outcome) VALUES (%s,%s,%s)", (sid, report_id, outcome))


async def test_transfer_start_possible_only_after_matched_report(env):
    db, pool, sid = env
    svc = ReportService(pool)
    rid = await _record(pool, sid)
    for sub in (_sub(rid, figure=1), _sub(rid, cause="null_discount")):
        r = await svc.submit_report(sid, sub)
        for outcome in (r.report.outcome, "matched"):
            with pytest.raises(psycopg.errors.Error):
                _start_transfer(db, sid, r.report.id, outcome)
    with db.admin() as c:
        assert c.execute("SELECT count(*) FROM app.report_submissions WHERE session_id=%s "
                         "AND outcome='matched'", (sid,)).fetchone()[0] == 0
        assert c.execute("SELECT count(*) FROM app.transfer_starts WHERE session_id=%s",
                         (sid,)).fetchone()[0] == 0
    m = await svc.submit_report(sid, _sub(rid))
    assert m.report.outcome == "matched"
    _start_transfer(db, sid, m.report.id, "matched")

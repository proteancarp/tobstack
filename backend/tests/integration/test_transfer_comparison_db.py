"""Transfer comparison integration tests (task 17.2).

Requirements: 11.1, 11.5, 11.7, 11.8, 11.11, 11.13, 9.7, 14.8, 14.10.
Real SQL through the executor; each outcome class appears at least once.
"""
from __future__ import annotations

import dataclasses
import uuid

import pytest
import pytest_asyncio

from app.assistance.service import AssistanceService
from app.case.check import verify_and_cache
from app.case.reveal import (
    clear_figures, clear_segment_reference, segment_reference_for_comparison)
from app.case.seed import seed_if_empty
from app.execution.executor import QueryExecutor, make_pool
from app.execution.rate_limiter import SlidingWindowLimiter
from app.transfer.classify import OUTCOMES, SEGMENTS
from app.transfer.service import TransferLocked, TransferNotStarted, TransferService

_FROM = """
FROM case_data.order_items oi JOIN case_data.orders o ON o.order_id = oi.order_id
JOIN case_data.customers c ON c.customer_id = o.customer_id"""

CORRECT_SQL = """
WITH g AS (
  SELECT c.customer_segment AS s,
         SUM(oi.quantity * oi.unit_price_minor_units - COALESCE(oi.discount_minor_units, 0)) AS v
  FROM order_items oi JOIN orders o ON o.order_id = oi.order_id
  JOIN customers c ON c.customer_id = o.customer_id
  WHERE o.status = 'Completed' GROUP BY c.customer_segment),
r AS (
  SELECT c.customer_segment AS s, SUM(rf.amount_minor_units) AS v
  FROM refunds rf JOIN orders o ON o.order_id = rf.order_id
  JOIN customers c ON c.customer_id = o.customer_id
  WHERE o.status = 'Completed' AND rf.status = 'Completed' GROUP BY c.customer_segment)
SELECT g.s AS segment, (g.v - COALESCE(r.v, 0))::bigint AS net
FROM g LEFT JOIN r ON r.s = g.s
"""

# Dashboard_Logic's defect per segment: refunds are joined to items before aggregation.
FANOUT_SQL = """
WITH g AS (
  SELECT c.customer_segment AS s,
         SUM(oi.quantity * oi.unit_price_minor_units - COALESCE(oi.discount_minor_units, 0)) AS v
  FROM order_items oi JOIN orders o ON o.order_id = oi.order_id
  JOIN customers c ON c.customer_id = o.customer_id
  WHERE o.status = 'Completed' GROUP BY c.customer_segment),
r AS (
  SELECT c.customer_segment AS s, SUM(rf.amount_minor_units) AS v
  FROM refunds rf JOIN orders o ON o.order_id = rf.order_id
  JOIN order_items oi ON oi.order_id = o.order_id
  JOIN customers c ON c.customer_id = o.customer_id
  WHERE o.status = 'Completed' AND rf.status = 'Completed' GROUP BY c.customer_segment)
SELECT g.s AS segment, (g.v - COALESCE(r.v, 0))::bigint AS net
FROM g LEFT JOIN r ON r.s = g.s
"""

THREE_COLS = "SELECT customer_segment, 1, 2 FROM customers"
SIX_HUNDRED = "SELECT 'Consumer' AS segment, quantity AS net FROM order_items LIMIT 600"
DELETE_SQL = "DELETE FROM orders"
DIV_ZERO = "SELECT customer_segment, 1/(quantity - quantity) FROM order_items, customers LIMIT 5"
SLOW_SQL = "SELECT count(*) FROM " + ", ".join(f"order_items t{i}" for i in range(6))


@pytest_asyncio.fixture
async def env(fresh_lab_db):
    db = fresh_lab_db
    seed_if_empty(db.url("lab_migrator"))
    verify_and_cache(db.url("lab_reference_ro"))
    learner = make_pool(db.url("lab_learner_ro"), max_size=4)
    app = make_pool(db.url("lab_app"), max_size=4)
    await learner.open()
    await app.open()
    try:
        yield db, learner, app
    finally:
        await learner.close()
        await app.close()
        clear_figures()
        clear_segment_reference()


def _session(db, matched: bool) -> uuid.UUID:
    sid = uuid.uuid4()
    with db.admin() as conn:
        conn.execute("INSERT INTO app.sessions (id, token_hash) VALUES (%s, %s)",
                     (sid, uuid.uuid4().bytes + uuid.uuid4().bytes))
        if matched:
            conn.execute(
                "INSERT INTO app.report_submissions (id, session_id, outcome, figure_matches, "
                "cause_matches) VALUES (%s, %s, 'matched', true, true)", (uuid.uuid4(), sid))
    return sid


def _counts(db, sid):
    with db.admin() as conn:
        e = conn.execute("SELECT count(*) FROM app.execution_records WHERE session_id=%s",
                         (sid,)).fetchone()[0]
        a = conn.execute("SELECT count(*) FROM app.transfer_attempts WHERE session_id=%s",
                         (sid,)).fetchone()[0]
    return e, a


async def test_every_outcome_one_record_one_attempt_atomically(env):
    db, learner, app = env
    now = [1000.0]
    limiter = SlidingWindowLimiter(clock=lambda: now[0], limit=9)
    executor = QueryExecutor(learner, app, limiter, statement_timeout_ms=300)
    svc = TransferService(app, executor)
    sid = _session(db, matched=True)
    await svc.start(sid)

    ref = segment_reference_for_comparison()
    assert set(ref) == set(SEGMENTS)

    plan = [
        (CORRECT_SQL, "matched"),
        (FANOUT_SQL, "value_mismatch"),
        (THREE_COLS, "structural_mismatch"),
        (SIX_HUNDRED, "structural_mismatch"),
        (DELETE_SQL, "rejected"),
        (DIV_ZERO, "execution_error"),
        (SLOW_SQL, "timeout"),
    ]
    results = []
    for n, (sql, expected) in enumerate(plan, start=1):
        res = await svc.submit_answer(sid, sql)
        results.append(res)
        assert res.classification.outcome == expected, (sql, res.execution.outcome)
        assert res.attempt_count == n
        assert _counts(db, sid) == (n, n)

    # rate_limited: fill the window (9 admitted: 7 above + 2 more), then the 10th is limited
    for _ in range(2):
        await svc.submit_answer(sid, CORRECT_SQL)
    limited = await svc.submit_answer(sid, CORRECT_SQL)
    assert limited.classification.outcome == "rate_limited"
    total = len(plan) + 3
    assert limited.attempt_count == total
    assert _counts(db, sid) == (total, total) and await svc.attempt_count(sid) == total

    with db.admin() as conn:
        rows = conn.execute(
            "SELECT t.outcome FROM app.transfer_attempts t JOIN app.execution_records e "
            "ON e.id = t.execution_record_id AND e.session_id = t.session_id "
            "WHERE t.session_id=%s AND e.context='transfer'", (sid,)).fetchall()
    assert len(rows) == total
    assert {r[0] for r in rows} == set(OUTCOMES)

    # fan-out query differs in every segment (dataset 2.6 / design)
    fan = results[1].classification
    assert fan.differing_segments == SEGMENTS

    # 11.8: mismatch results never expose the correct per-segment values
    for res in results:
        if res.classification.outcome in ("value_mismatch", "structural_mismatch"):
            blob = repr(dataclasses.asdict(res.classification))
            with db.admin() as conn:
                issue = conn.execute(
                    "SELECT structural_issue, differing_segments_json FROM app.transfer_attempts "
                    "t JOIN app.execution_records e ON e.id=t.execution_record_id "
                    "WHERE e.id=%s", (res.execution.record_id,)).fetchone()
            blob += repr(issue)
            for v in ref.values():
                assert str(v) not in blob


async def test_refused_before_start_and_locked_without_matched_report(env):
    db, learner, app = env
    svc = TransferService(app, QueryExecutor(learner, app, SlidingWindowLimiter()))
    unmatched = _session(db, matched=False)
    with pytest.raises(TransferLocked):
        await svc.start(unmatched)
    with pytest.raises(TransferNotStarted):
        await svc.submit_answer(unmatched, CORRECT_SQL)
    assert _counts(db, unmatched) == (0, 0)

    matched = _session(db, matched=True)
    with pytest.raises(TransferNotStarted):
        await svc.submit_answer(matched, CORRECT_SQL)
    assert _counts(db, matched) == (0, 0)
    await svc.start(matched)
    assert (await svc.submit_answer(matched, CORRECT_SQL)).classification.outcome == "matched"
    assert _counts(db, matched) == (1, 1)


async def test_not_attempted_until_transfer_starts(env):
    db, learner, app = env
    svc = TransferService(app, QueryExecutor(learner, app, SlidingWindowLimiter()))
    assistance = AssistanceService(app)
    sid = _session(db, matched=True)

    before = await assistance.get_levels(sid)
    assert before.transfer.value == "Not_Attempted"
    with pytest.raises(TransferNotStarted):
        await svc.submit_answer(sid, CORRECT_SQL)
    assert (await assistance.get_levels(sid)).transfer.value == "Not_Attempted"

    await svc.start(sid)
    after = await assistance.get_levels(sid)
    assert after.transfer.value != "Not_Attempted"

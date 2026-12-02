"""Smoke tests for the Transfer Service (task 17.1; full suite is 17.2)."""
from __future__ import annotations

import uuid

import pytest
import pytest_asyncio

from app.case.check import verify_and_cache
from app.case.reveal import clear_figures, clear_segment_reference
from app.case.seed import seed_if_empty
from app.execution.executor import QueryExecutor, make_pool
from app.execution.rate_limiter import SlidingWindowLimiter
from app.transfer.service import TransferLocked, TransferNotStarted, TransferService

ANSWER_SQL = """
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


async def test_start_requires_matched_report_and_is_idempotent(env):
    db, learner, app = env
    svc = TransferService(app, QueryExecutor(learner, app, SlidingWindowLimiter()))

    locked = _session(db, matched=False)
    with pytest.raises(TransferLocked):
        await svc.start(locked)
    assert not await svc.is_started(locked)

    sid = _session(db, matched=True)
    first = await svc.start(sid)
    second = await svc.start(sid)
    assert first.newly_started and not second.newly_started
    assert first.started_at == second.started_at
    assert await svc.is_started(sid)
    with db.admin() as conn:
        assert conn.execute("SELECT count(*) FROM app.transfer_starts WHERE session_id=%s",
                            (sid,)).fetchone()[0] == 1


async def test_answer_before_start_refused(env):
    db, learner, app = env
    svc = TransferService(app, QueryExecutor(learner, app, SlidingWindowLimiter()))
    sid = _session(db, matched=True)
    with pytest.raises(TransferNotStarted):
        await svc.submit_answer(sid, "SELECT 1 FROM customers")
    with db.admin() as conn:
        assert conn.execute("SELECT count(*) FROM app.execution_records WHERE session_id=%s",
                            (sid,)).fetchone()[0] == 0


async def test_answer_persists_record_and_attempt_atomically(env):
    db, learner, app = env
    svc = TransferService(app, QueryExecutor(learner, app, SlidingWindowLimiter()))
    sid = _session(db, matched=True)
    await svc.start(sid)

    good = await svc.submit_answer(sid, ANSWER_SQL)
    assert good.classification.outcome == "matched" and good.attempt_count == 1

    bad = await svc.submit_answer(sid, "SELECT customer_segment, 1 FROM customers")
    assert bad.classification.outcome == "structural_mismatch" and bad.attempt_count == 2

    rej = await svc.submit_answer(sid, "DELETE FROM orders")
    assert rej.classification.outcome == "rejected" and rej.attempt_count == 3

    with db.admin() as conn:
        rows = conn.execute(
            "SELECT e.context, e.outcome, t.outcome FROM app.transfer_attempts t "
            "JOIN app.execution_records e ON e.id = t.execution_record_id AND e.session_id = t.session_id "
            "WHERE t.session_id = %s ORDER BY t.attempted_at", (sid,)).fetchall()
        n_exec = conn.execute("SELECT count(*) FROM app.execution_records WHERE session_id=%s",
                              (sid,)).fetchone()[0]
    assert rows == [("transfer", "success", "matched"), ("transfer", "success", "structural_mismatch"),
                    ("transfer", "rejected", "rejected")]
    assert n_exec == 3 and await svc.attempt_count(sid) == 3

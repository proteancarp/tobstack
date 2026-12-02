"""Smoke tests for the Query Executor and Execution_Record persistence (task 6.3).

The full suites are tasks 6.6 and 6.7.
"""
from __future__ import annotations

import uuid

import pytest
import pytest_asyncio

from app.case.seed import seed_if_empty
from app.execution.executor import QueryExecutor, make_pool
from app.execution.rate_limiter import SlidingWindowLimiter
from app.execution.repository import get_execution_record, list_execution_records


@pytest_asyncio.fixture
async def env(fresh_lab_db):
    db = fresh_lab_db
    seed_if_empty(db.url("lab_migrator"))
    learner = make_pool(db.url("lab_learner_ro"), max_size=4)
    app = make_pool(db.url("lab_app"), max_size=4)
    await learner.open()
    await app.open()
    try:
        yield db, learner, app
    finally:
        await learner.close()
        await app.close()


def _new_session(db) -> uuid.UUID:
    sid = uuid.uuid4()
    with db.admin() as conn:
        conn.execute(
            "INSERT INTO app.sessions (id, token_hash) VALUES (%s, %s)",
            (sid, uuid.uuid4().bytes + uuid.uuid4().bytes),
        )
    return sid


async def _history(app, sid):
    async with app.connection() as conn:
        return await list_execution_records(conn, sid)


async def test_success_error_rejected_are_recorded(env):
    db, learner, app = env
    sid = _new_session(db)
    ex = QueryExecutor(learner, app, SlidingWindowLimiter())

    ok = await ex.execute(sid, "SELECT customer_id, customer_segment FROM customers")
    assert ok.outcome == "success"
    assert ok.columns == ["customer_id", "customer_segment"]
    assert ok.rows and ok.total_row_count == len(ok.rows)

    bad = await ex.execute(sid, "SELECT nope FROM orders")
    assert bad.outcome == "error" and bad.error_message

    rej = await ex.execute(sid, "DELETE FROM orders")
    assert rej.outcome == "rejected"
    assert rej.audit.outcome.value == "Unsupported"
    assert rej.rejection_category == "data_modification"

    unparse = await ex.execute(sid, "SELEC ((")
    assert unparse.outcome == "rejected"

    hist = await _history(app, sid)
    assert [r.outcome for r in hist] == ["success", "error", "rejected", "rejected"]
    assert hist[0].columns == ["customer_id", "customer_segment"]
    assert hist[2].audit_unsupported_reason == "data_modification"
    async with app.connection() as conn:
        got = await get_execution_record(conn, sid, ok.record_id)
        other = await get_execution_record(conn, uuid.uuid4(), ok.record_id)
    assert got is not None and got.query_text.startswith("SELECT customer_id")
    assert other is None

    with db.admin() as conn:  # nothing changed
        assert conn.execute("SELECT count(*) FROM case_data.orders").fetchone()[0] > 0


async def test_truncation_at_501_rows(env):
    db, learner, app = env
    sid = _new_session(db)
    ex = QueryExecutor(learner, app, SlidingWindowLimiter())
    res = await ex.execute(
        sid, "SELECT a.order_item_id FROM order_items a, order_items b, customers c LIMIT 600"
    )
    assert res.outcome == "success"
    assert res.row_count_returned == 500 and res.truncated and res.total_row_count is None


async def test_timeout_has_no_partial_rows(env):
    db, learner, app = env
    sid = _new_session(db)
    ex = QueryExecutor(learner, app, SlidingWindowLimiter(), statement_timeout_ms=300)
    res = await ex.execute(
        sid,
        "SELECT count(*) FROM order_items a, order_items b, order_items c, "
        "order_items d, order_items e",
    )
    assert res.outcome == "timeout"
    assert res.rows is None and res.columns is None
    (rec,) = await _history(app, sid)
    assert rec.outcome == "timeout" and rec.rows is None


async def test_rate_limited_is_recorded_and_not_executed(env):
    db, learner, app = env
    sid = _new_session(db)
    ex = QueryExecutor(learner, app, SlidingWindowLimiter(limit=2))
    await ex.execute(sid, "SELECT 1 FROM customers LIMIT 1")
    await ex.execute(sid, "SELECT 1 FROM customers LIMIT 1")
    limited = await ex.execute(sid, "SELECT 1 FROM customers LIMIT 1")
    assert limited.outcome == "rate_limited"
    assert limited.retry_after_s and limited.retry_after_s >= 1
    assert limited.rows is None and limited.audit.outcome.value in {"No_Findings", "Inconclusive", "Findings"}

    too_bad = await ex.execute(sid, "DROP TABLE orders")
    assert too_bad.outcome == "rate_limited"
    assert too_bad.audit.outcome.value == "Unsupported"

    hist = await _history(app, sid)
    assert [r.outcome for r in hist] == ["success", "success", "rate_limited", "rate_limited"]
    assert hist[2].retry_after_s == limited.retry_after_s


async def test_hook_runs_in_same_transaction(env):
    db, learner, app = env
    sid = _new_session(db)
    ex = QueryExecutor(learner, app, SlidingWindowLimiter())
    seen = []

    async def hook(conn, record_id, result):
        row = await (await conn.execute(
            "SELECT 1 FROM app.execution_records WHERE id = %s", (record_id,))).fetchone()
        seen.append((record_id, row is not None))

    res = await ex.execute(sid, "SELECT 1 FROM customers LIMIT 1", on_record=hook)
    assert seen == [(res.record_id, True)]

    async def failing(conn, record_id, result):
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        await ex.execute(sid, "SELECT 1 FROM customers LIMIT 1", on_record=failing)
    assert len(await _history(app, sid)) == 1  # failed hook rolled the record back

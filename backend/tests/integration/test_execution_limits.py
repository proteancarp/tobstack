"""Integration tests for execution limits and Execution_Record persistence (task 6.6).

**Property 8: Every submission produces exactly one Execution_Record with an Audit_Outcome**
**Validates: Requirements 4.6, 4.7, 4.11, 4.12, 5.1, 5.3, 5.6, 7.1, 14.6**
"""
from __future__ import annotations

import asyncio
import time
import uuid

import psycopg
import pytest
import pytest_asyncio

from app.case.seed import seed_if_empty
from app.execution.executor import QueryExecutor, make_pool
from app.execution.rate_limiter import SlidingWindowLimiter
from app.execution.repository import list_execution_records

AUDIT_VALUES = {"No_Findings", "Findings", "Inconclusive", "Unsupported"}
VALID = "SELECT customer_id FROM customers LIMIT 1"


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


def _spy(ex: QueryExecutor) -> list[str]:
    """Record every statement handed to the learner pool."""
    calls: list[str] = []
    original = ex._run_learner_sql

    async def spy(sql_text):
        calls.append(sql_text)
        return await original(sql_text)

    ex._run_learner_sql = spy  # type: ignore[method-assign]
    return calls


async def test_real_five_second_timeout_has_no_partial_rows(env):
    db, learner, app = env
    sid = _new_session(db)
    ex = QueryExecutor(learner, app, SlidingWindowLimiter())  # default 5 s timeout
    sql = "SELECT count(*) FROM " + ", ".join(f"order_items t{i}" for i in range(8))
    t0 = time.perf_counter()
    res = await ex.execute(sid, sql)
    elapsed = time.perf_counter() - t0
    assert res.outcome == "timeout"
    assert 4.5 <= elapsed < 15
    assert res.rows is None and res.columns is None
    (rec,) = await _history(app, sid)
    assert rec.outcome == "timeout" and rec.rows is None
    assert rec.audit_outcome in AUDIT_VALUES


async def test_read_only_enforced_on_learner_pool(env):
    db, learner, app = env
    sid = _new_session(db)
    ex = QueryExecutor(learner, app, SlidingWindowLimiter())
    with db.admin() as conn:
        before = conn.execute("SELECT count(*) FROM case_data.customers").fetchone()[0]
    # Bypass the validator: the database itself must refuse the write.
    run = await ex._run_learner_sql("DELETE FROM customers")
    assert run.outcome == "error" and run.rows is None
    with db.admin() as conn:
        assert conn.execute("SELECT count(*) FROM case_data.customers").fetchone()[0] == before


async def test_501_row_query_returns_500_truncated_total_unknown(env):
    db, learner, app = env
    sid = _new_session(db)
    ex = QueryExecutor(learner, app, SlidingWindowLimiter())
    res = await ex.execute(
        sid, "SELECT a.order_item_id FROM order_items a, order_items b, customers c LIMIT 501"
    )
    assert res.outcome == "success"
    assert res.row_count_returned == 500 and len(res.rows) == 500
    assert res.truncated is True and res.total_row_count is None
    (rec,) = await _history(app, sid)
    assert rec.truncated is True and rec.total_row_count is None and rec.row_count == 500

    exact = await ex.execute(sid, "SELECT customer_id FROM customers LIMIT 5")
    assert exact.truncated is False and exact.total_row_count == 5


async def test_concurrent_mixed_submissions_never_exceed_30_admissions(env):
    db, learner, app = env
    sid = _new_session(db)
    ex = QueryExecutor(learner, app, SlidingWindowLimiter())
    calls = _spy(ex)
    submissions = []
    for i in range(45):
        kind = i % 4
        if kind == 0:
            submissions.append(f"SELECT {i} FROM customers LIMIT 1")  # valid
        elif kind == 1:
            submissions.append("SELEC ((")  # unparseable
        elif kind == 2:
            submissions.append("SELECT 1 FROM customers -- " + "x" * 25_000)  # over-length
        else:
            submissions.append("DELETE FROM orders")  # validator-rejected
    results = await asyncio.gather(*(ex.execute(sid, s) for s in submissions))

    limited = [r for r in results if r.outcome == "rate_limited"]
    assert len(limited) == 45 - 30  # exactly 30 admitted
    assert all(r.retry_after_s >= 1 for r in limited)
    assert all(r.rows is None for r in limited)
    hist = await _history(app, sid)
    assert len(hist) == 45
    assert sum(1 for r in hist if r.outcome == "rate_limited") == 15
    # Only valid, admitted submissions reach PostgreSQL.
    executed_outcomes = [r for r in results if r.outcome in {"success", "error", "timeout"}]
    assert len(calls) == len(executed_outcomes)


async def test_31st_attempt_is_limited_recorded_not_executed_and_window_not_extended(env):
    db, learner, app = env
    now = [1000.0]
    limiter = SlidingWindowLimiter(clock=lambda: now[0])
    sid = _new_session(db)
    ex = QueryExecutor(learner, app, limiter)
    calls = _spy(ex)

    for _ in range(30):
        r = await ex.execute(sid, VALID)
        assert r.outcome == "success"
        now[0] += 0.5  # admitted at 1000.0 .. 1014.5
    assert len(calls) == 30

    now[0] = 1020.0
    first = await ex.execute(sid, VALID)
    assert first.outcome == "rate_limited"
    assert first.retry_after_s == 40  # oldest admitted 1000 leaves the window at 1060
    assert len(calls) == 30  # no PostgreSQL execution for the limited attempt
    assert first.audit.outcome.value in AUDIT_VALUES - {"Unsupported"}

    # Many refused attempts must not extend the window.
    for _ in range(5):
        assert (await ex.execute(sid, VALID)).outcome == "rate_limited"
    now[0] = 1060.0  # oldest admitted timestamp (1000.0) has just left the window
    again = await ex.execute(sid, VALID)
    assert again.outcome == "success"
    assert len(calls) == 31

    hist = await _history(app, sid)
    limited = [r for r in hist if r.outcome == "rate_limited"]
    assert len(limited) == 6 and all(r.retry_after_s for r in limited)
    assert limited[0].retry_after_s == 40


async def test_rate_limited_audit_outcomes(env):
    db, learner, app = env
    sid = _new_session(db)
    ex = QueryExecutor(learner, app, SlidingWindowLimiter(limit=1))
    await ex.execute(sid, VALID)

    parseable = await ex.execute(sid, "SELECT o.order_id FROM orders o")
    again = await ex.execute(sid, "SELECT o.order_id FROM orders o")
    assert parseable.outcome == again.outcome == "rate_limited"
    assert parseable.audit.outcome.value != "Unsupported"
    assert parseable.audit.outcome == again.audit.outcome  # deterministic

    unparseable = await ex.execute(sid, "SELEC ((")
    overlong = await ex.execute(sid, "SELECT 1 -- " + "x" * 25_000)
    invalid = await ex.execute(sid, "DROP TABLE orders")
    for r in (unparseable, overlong, invalid):
        assert r.outcome == "rate_limited"
        assert r.audit.outcome.value == "Unsupported"

    hist = await _history(app, sid)
    assert [r.audit_outcome for r in hist[-3:]] == ["Unsupported"] * 3
    assert hist[1].audit_outcome == parseable.audit.outcome.value


async def test_one_record_per_submission_for_every_outcome_class(env):
    db, learner, app = env
    sid = _new_session(db)
    ex = QueryExecutor(learner, app, SlidingWindowLimiter(limit=6), statement_timeout_ms=300)
    cases = [
        (VALID, "success"),
        ("SELECT nope FROM orders", "error"),
        ("DELETE FROM orders", "rejected"),
        ("SELEC ((", "rejected"),
        ("SELECT 1 -- " + "x" * 25_000, "rejected"),
        (
            "SELECT count(*) FROM " + ", ".join(f"order_items t{i}" for i in range(6)),
            "timeout",
        ),
        (VALID, "rate_limited"),
    ]
    for n, (sql, expected) in enumerate(cases, start=1):
        res = await ex.execute(sid, sql)
        assert res.outcome == expected
        hist = await _history(app, sid)
        assert len(hist) == n
        assert hist[-1].audit_outcome in AUDIT_VALUES
        assert hist[-1].outcome == expected


async def test_rerun_creates_new_record_and_retains_original(env):
    db, learner, app = env
    sid = _new_session(db)
    ex = QueryExecutor(learner, app, SlidingWindowLimiter())
    first = await ex.execute(sid, VALID)
    second = await ex.execute(sid, VALID)
    assert first.record_id != second.record_id
    hist = await _history(app, sid)
    assert [r.id for r in hist] == [first.record_id, second.record_id]
    assert hist[0].query_text == hist[1].query_text == VALID
    assert hist[0].submitted_at <= hist[1].submitted_at


async def test_lab_app_cannot_modify_or_delete_records(env):
    db, learner, app = env
    sid = _new_session(db)
    ex = QueryExecutor(learner, app, SlidingWindowLimiter())
    res = await ex.execute(sid, VALID)
    with db.connect("lab_app") as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("UPDATE app.execution_records SET outcome = 'error' WHERE id = %s",
                         (res.record_id,))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("DELETE FROM app.execution_records WHERE id = %s", (res.record_id,))
    (rec,) = await _history(app, sid)
    assert rec.outcome == "success"

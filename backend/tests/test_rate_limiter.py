"""Deterministic rate limiter tests with a fake clock (Requirements 4.11, 4.12)."""

from uuid import uuid4

import pytest
from app.config import TRANSPORT_BODY_CAP_BYTES
from app.execution.rate_limiter import SlidingWindowLimiter


class FakeClock:
    def __init__(self, t: float = 1000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def make(limit: int = 30, window_s: float = 60.0):
    clock = FakeClock()
    return clock, SlidingWindowLimiter(clock=clock, limit=limit, window_s=window_s)


async def test_first_30_admitted_31st_limited():
    clock, lim = make()
    sid = uuid4()
    for i in range(30):
        a = await lim.admit(sid)
        assert a.admitted and a.retry_after_s is None, i
        clock.t += 1.0
    a = await lim.admit(sid)
    assert not a.admitted
    assert a.retry_after_s is not None


async def test_limiter_is_agnostic_to_submission_content():
    # The limiter receives only the session id, so valid, unparseable,
    # validator-rejected and over-length submissions are all counted alike.
    clock, lim = make()
    sid = uuid4()
    kinds = ["valid", "unparseable", "rejected", "over_length"]
    for i in range(30):
        _ = kinds[i % 4]
        assert (await lim.admit(sid)).admitted
    assert not (await lim.admit(sid)).admitted


async def test_limited_attempts_do_not_extend_window():
    clock, lim = make()
    sid = uuid4()
    for _ in range(30):
        await lim.admit(sid)  # all at t=1000
    a = await lim.admit(sid)
    assert not a.admitted
    wait = a.retry_after_s
    assert wait == 60
    # Many refused attempts meanwhile.
    for _ in range(25):
        clock.t += 2
        assert not (await lim.admit(sid)).admitted
    # Elapsed is 50s; still limited, retry_after shrinks (not extended).
    a = await lim.admit(sid)
    assert not a.admitted and a.retry_after_s == 10
    clock.t += a.retry_after_s
    assert (await lim.admit(sid)).admitted


async def test_waiting_retry_after_admits_after_refusals():
    clock, lim = make()
    sid = uuid4()
    for _ in range(30):
        await lim.admit(sid)
    for _ in range(100):
        assert not (await lim.admit(sid)).admitted
    clock.t += 60
    assert (await lim.admit(sid)).admitted


async def test_window_rolls():
    clock, lim = make()
    sid = uuid4()
    await lim.admit(sid)  # t=1000
    clock.t = 1030
    for _ in range(29):
        await lim.admit(sid)  # 29 at t=1030
    assert not (await lim.admit(sid)).admitted
    clock.t = 1059.9  # oldest (1000) still inside window
    assert not (await lim.admit(sid)).admitted
    clock.t = 1060.0  # oldest leaves: exactly one slot frees
    assert (await lim.admit(sid)).admitted
    assert not (await lim.admit(sid)).admitted


async def test_retry_after_from_oldest_rounded_up_min_1():
    clock, lim = make()
    sid = uuid4()
    await lim.admit(sid)  # oldest at 1000
    clock.t = 1010.25
    for _ in range(29):
        await lim.admit(sid)
    clock.t = 1030.5
    a = await lim.admit(sid)
    # 1000 + 60 - 1030.5 = 29.5 -> 30
    assert not a.admitted and a.retry_after_s == 30
    clock.t = 1059.9999
    a = await lim.admit(sid)
    # remaining 0.0001 -> rounded up to 1
    assert not a.admitted and a.retry_after_s == 1


async def test_sessions_independent():
    clock, lim = make()
    a, b = uuid4(), uuid4()
    for _ in range(30):
        await lim.admit(a)
    assert not (await lim.admit(a)).admitted
    for _ in range(30):
        assert (await lim.admit(b)).admitted
    assert not (await lim.admit(b)).admitted


def test_transport_cap_constant():
    # The 413 cap is enforced at the HTTP layer before the handler, so the
    # limiter never sees such requests. The middleware-level assertion
    # (limiter.admit not called, nothing recorded) is covered in task 9.4.
    assert TRANSPORT_BODY_CAP_BYTES == 100_000


class _Admission:
    admitted = False
    retry_after_s = 17


class RecordingLimiter:
    def __init__(self, events: list) -> None:
        self.events = events
        self.calls: list = []

    async def admit(self, session_id):
        self.calls.append(session_id)
        self.events.append("admit")
        return _Admission()


class _Ctx:
    def __init__(self, on_enter=None) -> None:
        self.on_enter = on_enter

    async def __aenter__(self):
        if self.on_enter:
            self.on_enter()
        return self

    async def __aexit__(self, *exc):
        return False

    def transaction(self):
        return _Ctx()


class FakePool:
    def __init__(self) -> None:
        self.opened = 0

    def connection(self):
        self.opened += 1
        return _Ctx()


@pytest.mark.parametrize(
    "kind,text",
    [
        ("valid", "SELECT 1"),
        ("unparseable", "SELEC FROM ((("),
        ("rejected", "DROP TABLE case_data.x"),
        ("over_length", "SELECT '" + "a" * 100 + "'"),
    ],
)
async def test_executor_admits_once_before_validation_and_skips_learner_run(
    monkeypatch, kind, text
):
    from app.audit.core import AuditOutcome
    from app.execution import executor as ex

    events: list = []
    real_validate = ex.validate_sql

    def spy_validate(*a, **k):
        events.append("validate")
        return real_validate(*a, **k)

    inserted: list = []

    async def fake_insert(conn, rec):
        inserted.append(rec)

    monkeypatch.setattr(ex, "validate_sql", spy_validate)
    monkeypatch.setattr(ex, "insert_execution_record", fake_insert)

    limiter = RecordingLimiter(events)
    learner = FakePool()
    executor = ex.QueryExecutor(learner, FakePool(), limiter, max_query_chars=50)
    sid = uuid4()
    hooked: list = []

    async def hook(conn, record_id, result):
        hooked.append(result)

    result = await executor.execute(sid, text, on_record=hook)

    assert limiter.calls == [sid]
    assert events.count("admit") == 1 and events[0] == "admit"
    assert "validate" in events[1:]
    assert learner.opened == 0
    assert result.outcome == ex.OUTCOME_RATE_LIMITED
    assert result.retry_after_s == 17
    assert len(inserted) == 1 and len(hooked) == 1
    rec = inserted[0]
    assert rec.outcome == "rate_limited" and rec.retry_after_s == 17
    if kind == "valid":
        expected = ex.audit_validated(real_validate(text, 50)).outcome
        assert result.audit.outcome is expected
    else:
        assert result.audit.outcome is AuditOutcome.UNSUPPORTED
        assert rec.audit_outcome == "Unsupported"

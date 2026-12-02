"""Integration + unit tests for the Consent Service (task 14.1).

**Validates: Requirements 8.2, 8.4, 8.5, 8.6, 8.7, 8.18**
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import psycopg
import pytest
import pytest_asyncio

from app.consent.service import (
    ConsentService, ConsentState, InvalidConsentDecision, ai_permitted, state_from_decision,
)
from app.execution.executor import make_pool
from app.sessions.service import SessionService


@pytest_asyncio.fixture
async def env(fresh_lab_db):
    pool = make_pool(fresh_lab_db.url("lab_app"), max_size=3)
    await pool.open()
    try:
        yield fresh_lab_db, ConsentService(pool), SessionService(pool), pool
    finally:
        await pool.close()


def test_pure_state_and_gate():
    on, off = SimpleNamespace(ai_prosecutor_enabled=True), SimpleNamespace(ai_prosecutor_enabled=False)
    assert state_from_decision(None).state == "not_given"
    assert not ai_permitted(state_from_decision(None), on)
    assert ai_permitted(ConsentState("granted"), on)
    assert not ai_permitted(ConsentState("granted"), off)
    for s in ("declined", "withdrawn"):
        assert not ai_permitted(ConsentState(s), on)


async def test_default_and_transitions(env):
    db, svc, sess, pool = env
    ctx, _ = await sess.create_session()
    sid = ctx.session_id
    on = SimpleNamespace(ai_prosecutor_enabled=True)
    assert (await svc.current_state(sid)).state == "not_given"
    assert not await svc.is_ai_permitted(sid, on)
    await svc.record(sid, "grant")
    assert await svc.is_ai_permitted(sid, on)
    assert not await svc.is_ai_permitted(sid, SimpleNamespace(ai_prosecutor_enabled=False))
    await svc.record(sid, "withdraw")
    assert (await svc.current_state(sid)).state == "withdrawn"
    assert not await svc.is_ai_permitted(sid, on)
    await svc.record(sid, "decline")
    assert (await svc.current_state(sid)).state == "declined"
    await svc.record(sid, "grant")
    assert (await svc.current_state(sid)).granted
    assert [e["decision"] for e in await svc.history(sid)] == [
        "granted", "withdrawn", "declined", "granted"]


async def test_withdraw_without_grant_is_recorded(env):
    _, svc, sess, _ = env
    ctx, _ = await sess.create_session()
    assert (await svc.record(ctx.session_id, "withdraw")).state == "withdrawn"
    assert len(await svc.history(ctx.session_id)) == 1


async def test_invalid_decision_rejected_nothing_recorded(env):
    _, svc, sess, _ = env
    ctx, _ = await sess.create_session()
    with pytest.raises(InvalidConsentDecision):
        await svc.record(ctx.session_id, "maybe")
    assert await svc.history(ctx.session_id) == []


async def test_sessions_isolated_and_assistance_untouched(env):
    db, svc, sess, pool = env
    a, _ = await sess.create_session()
    b, _ = await sess.create_session()
    await svc.record(a.session_id, "grant")
    assert (await svc.current_state(b.session_id)).state == "not_given"
    await svc.record(a.session_id, "decline")
    with db.admin() as conn:
        assert conn.execute("SELECT count(*) FROM app.assistance_records").fetchone()[0] == 0


async def test_append_only_for_lab_app(env):
    db, svc, sess, _ = env
    ctx, _ = await sess.create_session()
    await svc.record(ctx.session_id, "grant")
    with db.connect("lab_app") as conn:
        for sql in ("UPDATE app.consent_events SET decision='declined'",
                    "DELETE FROM app.consent_events"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(sql)

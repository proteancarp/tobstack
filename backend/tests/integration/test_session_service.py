"""Integration tests for the Session Service (task 8.1).

**Validates: Requirements 1.7, 12.1, 12.2, 12.4, 12.7**
"""
from __future__ import annotations

import hashlib
import uuid

import pytest_asyncio

from app.execution.executor import make_pool
from app.sessions.cookies import decode_token
from app.sessions.service import SessionService


@pytest_asyncio.fixture
async def svc_env(fresh_lab_db):
    pool = make_pool(fresh_lab_db.url("lab_app"), max_size=2)
    await pool.open()
    try:
        yield fresh_lab_db, SessionService(pool), pool
    finally:
        await pool.close()


async def test_create_resolve_stores_only_hash(svc_env):
    db, svc, _ = svc_env
    ctx, token = await svc.create_session()
    with db.admin() as conn:
        (h,) = conn.execute("SELECT token_hash FROM app.sessions WHERE id=%s",
                            (ctx.session_id,)).fetchone()
    assert bytes(h) == hashlib.sha256(decode_token(token)).digest()
    got = await svc.resolve_session(token)
    assert got is not None and got.session_id == ctx.session_id
    assert await svc.resolve_session(None) is None
    assert await svc.resolve_session("A" * 43) is None       # well-formed, unknown
    assert await svc.resolve_session("garbage") is None       # malformed


async def test_touch_is_throttled_to_once_a_minute(svc_env):
    db, svc, _ = svc_env
    ctx, _ = await svc.create_session()
    assert await svc.touch(ctx.session_id) is False           # just created
    with db.admin() as conn:
        conn.execute("UPDATE app.sessions SET last_active_at = now() - interval '2 minutes' "
                     "WHERE id=%s", (ctx.session_id,))
    assert await svc.touch(ctx.session_id) is True
    assert await svc.touch(ctx.session_id) is False           # throttled again


async def test_transfer_started_derives_from_transfer_starts_row(svc_env):
    db, svc, pool = svc_env
    ctx, token = await svc.create_session()
    assert (await svc.resolve_session(token)).transfer_started is False
    rid = uuid.uuid4()
    async with pool.connection() as conn:                     # as lab_app
        await conn.execute(
            "INSERT INTO app.report_submissions (id, session_id, outcome, figure_matches, "
            "cause_matches) VALUES (%s,%s,'matched',true,true)", (rid, ctx.session_id))
        await conn.execute(
            "INSERT INTO app.transfer_starts (session_id, report_submission_id, report_outcome) "
            "VALUES (%s,%s,'matched')", (ctx.session_id, rid))
    got = await svc.resolve_session(token)
    assert got.transfer_started and got.transfer_started_at is not None

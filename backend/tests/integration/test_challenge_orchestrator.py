"""Integration tests: challenge orchestration paths and persistence (task 14.3).

Real PostgreSQL (lab_app) with the FakeAdapter spy as the provider.

**Validates: Requirements 8.1, 8.2, 8.6, 8.10, 8.12 to 8.15, 8.17, 8.21, 14.7**
"""
from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import psycopg
import pytest
import pytest_asyncio

from app.consent.service import ConsentService
from app.execution.executor import make_pool
from app.prosecutor.adapter import AdapterError
from app.prosecutor.fake import FakeAdapter
from app.prosecutor.repository import ChallengeRepository
from app.prosecutor.service import ChallengeOrchestrator
from app.reasoning.models import ValidationError
from app.reasoning.service import ReasoningService
from app.sessions.repository_base import NotFoundError
from app.sessions.service import SessionService

ON = SimpleNamespace(ai_prosecutor_enabled=True)
OFF = SimpleNamespace(ai_prosecutor_enabled=False)
FORBIDDEN = frozenset({987654, 3210})

VALID = {"challenge_kind": "audit_finding_unaddressed",
         "question": "How does the auditor finding on your linked query change your conclusion?",
         "evidence_refs": [{"type": "audit_finding", "id": "F1"},
                           {"type": "execution_record", "id": "E1"}]}


@pytest_asyncio.fixture
async def env(fresh_lab_db):
    pool = make_pool(fresh_lab_db.url("lab_app"), max_size=3)
    await pool.open()
    try:
        sess, reasoning = SessionService(pool), ReasoningService(pool)
        ctx, _ = await sess.create_session()
        sid = ctx.session_id
        rid = uuid.uuid4()
        async with pool.connection() as conn:
            await conn.execute(
                "INSERT INTO app.execution_records (id, session_id, context, query_text, "
                "submitted_at, outcome, duration_ms, row_count, columns_json, rows_json, "
                "audit_outcome, audit_findings_json) VALUES (%s,%s,'investigation',%s,now(),"
                "'success',1,1,'[\"n\"]','[[1]]','Findings',%s)",
                (rid, sid, "SELECT count(*) AS n FROM case_data.refunds",
                 json.dumps([{"rule_id": "R1", "matched_part": "COUNT(*)", "reason": "x"}])))
        h = await reasoning.create_hypothesis(sid, "Refund totals are off", "dashboard", "High")
        await reasoning.link_evidence(sid, h.id, [rid], "counted refunds")
        yield SimpleNamespace(db=fresh_lab_db, pool=pool, sid=sid, node=h, rid=rid,
                              reasoning=reasoning, sess=sess, consent=ConsentService(pool))
    finally:
        await pool.close()


def orch(env, settings, adapter, timeout_s=15.0):
    return ChallengeOrchestrator(env.pool, settings, adapter, FORBIDDEN, timeout_s=timeout_s)


async def _assistance_count(env) -> int:
    async with env.pool.connection() as conn:
        cur = await conn.execute("SELECT count(*) FROM app.assistance_records")
        return (await cur.fetchone())[0]


async def test_flag_off_never_calls_adapter(env):
    await env.consent.record(env.sid, "grant")
    fa = FakeAdapter([VALID])
    c = await orch(env, OFF, fa).challenge(env.sid, env.node.id)
    assert fa.call_count == 0
    assert (c.source, c.fallback_reason, c.label) == ("scripted", "flag_off", "Scripted")
    assert c.challenge_kind == "audit_finding_unaddressed" and c.text.endswith("?")


@pytest.mark.parametrize("decision", [None, "decline", "withdraw"])
async def test_no_consent_never_calls_adapter(env, decision):
    if decision:
        await env.consent.record(env.sid, "grant")
        await env.consent.record(env.sid, decision)
    fa = FakeAdapter([VALID])
    c = await orch(env, ON, fa).challenge(env.sid, env.node.id)
    assert fa.call_count == 0
    assert (c.source, c.fallback_reason) == ("scripted", "no_consent")


async def test_no_provider_falls_back(env):
    await env.consent.record(env.sid, "grant")
    c = await orch(env, ON, None).challenge(env.sid, env.node.id)
    assert (c.source, c.fallback_reason) == ("scripted", "no_provider")


@pytest.mark.parametrize("script,reason", [
    ([AdapterError("down")], "provider_error"),
    ([RuntimeError("boom")], "provider_error"),
    (["{not json"], "validation_failed:parse"),
    ([{**VALID, "evidence_refs": [{"type": "audit_finding", "id": "F7"}]}],
     "validation_failed:evidence_ref"),
    ([{**VALID, "question": "Is the true total 987654 after all?"}],
     "validation_failed:forbidden_figure"),
    ([{**VALID, "extra": 1}], "validation_failed:schema"),
])
async def test_ai_failures_fall_back_with_reason(env, script, reason):
    await env.consent.record(env.sid, "grant")
    fa = FakeAdapter(script)
    c = await orch(env, ON, fa).challenge(env.sid, env.node.id)
    assert fa.call_count == 1 and fa.calls[0].timeout_s == 15.0
    assert (c.source, c.fallback_reason) == ("scripted", reason)


async def test_timeout_falls_back(env):
    await env.consent.record(env.sid, "grant")
    fa = FakeAdapter([VALID], delay_s=2)
    c = await orch(env, ON, fa, timeout_s=0.05).challenge(env.sid, env.node.id)
    assert (c.source, c.fallback_reason) == ("scripted", "timeout")


async def test_valid_ai_response_persisted_as_ai(env):
    await env.consent.record(env.sid, "grant")
    fa = FakeAdapter([json.dumps(VALID)])
    c = await orch(env, ON, fa).challenge(env.sid, env.node.id)
    assert (c.source, c.fallback_reason, c.label) == ("ai", None, "AI-generated")
    assert c.text == VALID["question"]
    payload = json.dumps(fa.calls[0].context.to_payload())
    assert str(env.sid) not in payload and "987654" not in payload
    async with env.pool.connection() as conn:
        stored = await ChallengeRepository(conn, env.sid).list_for_node(env.node.id)
    assert len(stored) == 1 and stored[0].source == "ai"
    assert stored[0].reasoning_node_id == env.node.id
    assert {(r["type"], r["ref"]) for r in stored[0].evidence_refs} == {
        ("audit_finding", "F1"), ("execution_record", "E1")}
    assert {r["id"] for r in stored[0].evidence_refs} == {str(env.rid)}


async def test_each_request_appends_and_never_counts_as_hint(env):
    o = orch(env, OFF, None)
    await o.challenge(env.sid, env.node.id)
    await o.challenge(env.sid, env.node.id)
    async with env.pool.connection() as conn:
        assert len(await ChallengeRepository(conn, env.sid).list_for_node()) == 2
    assert await _assistance_count(env) == 0
    with env.db.connect("lab_app") as c, pytest.raises(psycopg.errors.InsufficientPrivilege):
        c.execute("UPDATE app.challenges SET text='x'")
    with env.db.connect("lab_app") as c, pytest.raises(psycopg.errors.InsufficientPrivilege):
        c.execute("DELETE FROM app.challenges")


async def test_falsified_node_gets_falsified_fallback(env):
    links = await env.reasoning.link_evidence(env.sid, env.node.id, [env.rid], "again")
    await env.reasoning.change_status(env.sid, env.node.id, "Falsified", [links[0].id], "no")
    c = await orch(env, OFF, None).challenge(env.sid, env.node.id)
    assert c.challenge_kind == "falsified_not_revised"


async def test_other_session_node_not_found_and_status_node_rejected(env):
    other, _ = await env.sess.create_session()
    o = orch(env, OFF, None)
    with pytest.raises(NotFoundError):
        await o.challenge(other.session_id, env.node.id)
    with pytest.raises(NotFoundError):
        await o.challenge(env.sid, uuid.uuid4())
    links = await env.reasoning.link_evidence(env.sid, env.node.id, [env.rid], "n")
    s = await env.reasoning.change_status(env.sid, env.node.id, "Supported", [links[0].id], "ok")
    with pytest.raises(ValidationError):
        await o.challenge(env.sid, s.id)

"""Integration tests for the reasoning service (task 11.1).

**Validates: Requirements 6.1 to 6.9**
"""
from __future__ import annotations

import uuid

import psycopg
import pytest
import pytest_asyncio

from app.execution.executor import make_pool
from app.reasoning.models import EvidenceRequiredError, ValidationError
from app.reasoning.service import ReasoningService
from app.sessions.repository_base import NotFoundError
from app.sessions.service import SessionService


@pytest_asyncio.fixture
async def env(fresh_lab_db):
    pool = make_pool(fresh_lab_db.url("lab_app"), max_size=3)
    await pool.open()
    try:
        yield fresh_lab_db, ReasoningService(pool), SessionService(pool), pool
    finally:
        await pool.close()


async def _record(pool, session_id) -> uuid.UUID:
    rid = uuid.uuid4()
    async with pool.connection() as conn:
        await conn.execute(
            "INSERT INTO app.execution_records (id, session_id, context, query_text, submitted_at, "
            "outcome, duration_ms, audit_outcome) VALUES (%s,%s,'investigation','select 1',now(),"
            "'success',1,'No_Findings')", (rid, session_id))
    return rid


async def test_full_flow_preserves_nodes(env):
    db, svc, sess, pool = env
    ctx, _ = await sess.create_session()
    sid = ctx.session_id
    h = await svc.create_hypothesis(sid, "Refunds double count", "joins", "Medium")
    assert h.status == "Open"
    rec = await _record(pool, sid)
    with pytest.raises(EvidenceRequiredError):
        await svc.change_status(sid, h.id, "Supported", [], "looks right")
    links = await svc.link_evidence(sid, h.id, [rec], "row counts")
    s = await svc.change_status(sid, h.id, "Falsified", [links[0].id], "no effect")
    assert s.node_type == "status_change"
    g = await svc.get_graph(sid)
    by = {v.node.id: v for v in g.nodes}
    assert by[h.id].current_status == "Falsified"
    assert len(by[s.id].evidence_links) == 1
    b = await svc.start_branch(sid, h.id, "Fan-out", "new idea", "Low")
    r = await svc.revise_hypothesis(sid, b.id, "Fan-out of refunds", "better", "High")
    g = await svc.get_graph(sid)
    by = {v.node.id: v for v in g.nodes}
    assert by[b.id].current_status == "Revised" and by[r.id].current_status == "Open"
    assert {e.relationship for e in g.edges} == {"falsified_by", "branched_from", "revised_from"}
    assert len(g.nodes) == 4
    with pytest.raises(ValidationError):   # branch needs a Falsified hypothesis
        await svc.start_branch(sid, r.id, "x", "y", "Low")
    with db.connect("lab_app") as c, pytest.raises(psycopg.errors.InsufficientPrivilege):
        c.execute("UPDATE app.reasoning_nodes SET claim='z'")


async def test_cross_session_evidence_rejected(env):
    _, svc, sess, pool = env
    a, _ = await sess.create_session()
    b, _ = await sess.create_session()
    ha = await svc.create_hypothesis(a.session_id, "c", "r", "Low")
    rec_b = await _record(pool, b.session_id)
    with pytest.raises(NotFoundError):
        await svc.link_evidence(a.session_id, ha.id, [rec_b], "note")
    with pytest.raises(NotFoundError):       # other session's node
        await svc.link_evidence(b.session_id, ha.id, [rec_b], "note")
    assert (await svc.get_graph(b.session_id)).nodes == []


async def test_query_execution_creates_no_node(env):
    _, svc, sess, pool = env
    ctx, _ = await sess.create_session()
    await _record(pool, ctx.session_id)      # a persisted Execution_Record, as the executor does
    assert (await svc.get_graph(ctx.session_id)).nodes == []

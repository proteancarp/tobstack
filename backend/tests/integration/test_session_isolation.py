"""Session isolation integration tests (task 8.4).

All inserts run as lab_app. HTTP-level confirmation that non-owned and nonexistent ids give
identical 404 responses is covered in task 9.4; here it is checked at the repository/base level.

**Validates: Requirements 12.2, 12.4, 12.5, 14.6**
"""
from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from psycopg import errors
from psycopg.types.json import Jsonb

from app.execution.executor import make_pool
from app.execution.repository import get_execution_record
from app.sessions.cookies import decode_token
from app.sessions.repository_base import (
    NOT_FOUND_BODY,
    NOT_FOUND_STATUS,
    NotFoundError,
    SessionScopedRepository,
)
from app.sessions.service import SessionService

OWNED_TABLES = (
    "execution_records", "reasoning_nodes", "reasoning_edges", "evidence_links",
    "assistance_records", "consent_events", "challenges", "report_submissions",
    "report_evidence", "report_hypotheses", "transfer_starts", "transfer_attempts",
)


def uid() -> uuid.UUID:
    return uuid.uuid4()


def new_session(conn, last_active: datetime | None = None) -> uuid.UUID:
    sid = uid()
    token_hash = hashlib.sha256(uuid.uuid4().bytes).digest()
    if last_active is None:
        conn.execute("INSERT INTO app.sessions (id, token_hash) VALUES (%s,%s)", (sid, token_hash))
    else:
        conn.execute("INSERT INTO app.sessions (id, token_hash, created_at, last_active_at) "
                     "VALUES (%s,%s,%s,%s)", (sid, token_hash, last_active, last_active))
    return sid


def new_exec(conn, sid) -> uuid.UUID:
    eid = uid()
    conn.execute(
        "INSERT INTO app.execution_records (id, session_id, context, query_text, submitted_at, "
        "outcome, duration_ms, audit_outcome) VALUES (%s,%s,'investigation','SELECT 1',now(),"
        "'success',1,'No_Findings')", (eid, sid))
    return eid


def new_node(conn, sid) -> uuid.UUID:
    nid = uid()
    conn.execute("INSERT INTO app.reasoning_nodes (id, session_id, node_type, claim) "
                 "VALUES (%s,%s,'hypothesis','c')", (nid, sid))
    return nid


def new_report(conn, sid, outcome="matched") -> uuid.UUID:
    rid = uid()
    if outcome == "matched":
        conn.execute("INSERT INTO app.report_submissions (id, session_id, outcome, figure_matches, "
                     "cause_matches) VALUES (%s,%s,'matched',true,true)", (rid, sid))
    else:
        conn.execute("INSERT INTO app.report_submissions (id, session_id, outcome, figure_matches, "
                     "cause_matches) VALUES (%s,%s,'figure_mismatch',false,true)", (rid, sid))
    return rid


def populate(conn, sid) -> None:
    """One row in every owned table for the session."""
    ex = new_exec(conn, sid)
    n1, n2 = new_node(conn, sid), new_node(conn, sid)
    conn.execute("INSERT INTO app.reasoning_edges (id, session_id, from_node_id, to_node_id, "
                 "relationship) VALUES (%s,%s,%s,%s,'revised_from')", (uid(), sid, n2, n1))
    conn.execute("INSERT INTO app.evidence_links (id, session_id, reasoning_node_id, "
                 "execution_record_id, note) VALUES (%s,%s,%s,%s,'n')", (uid(), sid, n1, ex))
    conn.execute("INSERT INTO app.assistance_records (id, session_id, phase, stage, tier, hint_id) "
                 "VALUES (%s,%s,'investigation','s',1,'h')", (uid(), sid))
    conn.execute("INSERT INTO app.consent_events (id, session_id, decision) "
                 "VALUES (%s,%s,'granted')", (uid(), sid))
    conn.execute("INSERT INTO app.challenges (id, session_id, reasoning_node_id, source, "
                 "challenge_kind, text, evidence_refs_json) VALUES (%s,%s,%s,'scripted','k','t',%s)",
                 (uid(), sid, n1, Jsonb([])))
    rep = new_report(conn, sid)
    conn.execute("INSERT INTO app.report_evidence (id, session_id, report_submission_id, "
                 "execution_record_id, role, note) VALUES (%s,%s,%s,%s,'supporting','n')",
                 (uid(), sid, rep, ex))
    conn.execute("INSERT INTO app.report_hypotheses (session_id, report_submission_id, "
                 "reasoning_node_id, final_status) VALUES (%s,%s,%s,'Supported')", (sid, rep, n1))
    conn.execute("INSERT INTO app.transfer_starts (session_id, report_submission_id) "
                 "VALUES (%s,%s)", (sid, rep))
    ex2 = new_exec(conn, sid)
    conn.execute("INSERT INTO app.transfer_attempts (id, session_id, execution_record_id, outcome) "
                 "VALUES (%s,%s,%s,'matched')", (uid(), sid, ex2))


def count(conn, table, sid) -> int:
    return conn.execute(f"SELECT count(*) FROM app.{table} WHERE session_id=%s", (sid,)).fetchone()[0]


@pytest.fixture
def two(lab_db):
    """Sessions A and B with an execution record, node and matched report each."""
    with lab_db.connect("lab_app") as conn:
        a, b = new_session(conn), new_session(conn)
        data = {
            s: {"exec": new_exec(conn, s), "node": new_node(conn, s), "report": new_report(conn, s)}
            for s in (a, b)
        }
        yield conn, a, b, data


def fk_fail(conn, sql, params):
    with pytest.raises(errors.ForeignKeyViolation):
        conn.execute(sql, params)


# --- composite FKs -------------------------------------------------------------------------

def test_evidence_link_rejects_foreign_node_and_foreign_record(two):
    conn, a, b, d = two
    sql = ("INSERT INTO app.evidence_links (id, session_id, reasoning_node_id, execution_record_id, "
           "note) VALUES (%s,%s,%s,%s,'n')")
    fk_fail(conn, sql, (uid(), b, d[a]["node"], d[b]["exec"]))
    fk_fail(conn, sql, (uid(), b, d[b]["node"], d[a]["exec"]))
    conn.execute(sql, (uid(), b, d[b]["node"], d[b]["exec"]))  # own rows succeed


def test_challenge_rejects_foreign_node(two):
    conn, a, b, d = two
    sql = ("INSERT INTO app.challenges (id, session_id, reasoning_node_id, source, challenge_kind, "
           "text) VALUES (%s,%s,%s,'scripted','k','t')")
    fk_fail(conn, sql, (uid(), b, d[a]["node"]))
    conn.execute(sql, (uid(), b, d[b]["node"]))


def test_report_evidence_rejects_foreign_report_and_record(two):
    conn, a, b, d = two
    sql = ("INSERT INTO app.report_evidence (id, session_id, report_submission_id, "
           "execution_record_id, role, note) VALUES (%s,%s,%s,%s,'supporting','n')")
    fk_fail(conn, sql, (uid(), b, d[a]["report"], d[b]["exec"]))
    fk_fail(conn, sql, (uid(), b, d[b]["report"], d[a]["exec"]))
    conn.execute(sql, (uid(), b, d[b]["report"], d[b]["exec"]))


def test_report_hypotheses_reject_foreign_report_and_node(two):
    conn, a, b, d = two
    sql = ("INSERT INTO app.report_hypotheses (session_id, report_submission_id, "
           "reasoning_node_id, final_status) VALUES (%s,%s,%s,'Supported')")
    fk_fail(conn, sql, (b, d[a]["report"], d[b]["node"]))
    fk_fail(conn, sql, (b, d[b]["report"], d[a]["node"]))
    conn.execute(sql, (b, d[b]["report"], d[b]["node"]))


def test_transfer_starts_reject_foreign_report(two):
    conn, a, b, d = two
    fk_fail(conn, "INSERT INTO app.transfer_starts (session_id, report_submission_id) "
                  "VALUES (%s,%s)", (b, d[a]["report"]))
    conn.execute("INSERT INTO app.transfer_starts (session_id, report_submission_id) "
                 "VALUES (%s,%s)", (b, d[b]["report"]))


def test_transfer_attempts_reject_foreign_record_and_missing_start(two):
    conn, a, b, d = two
    sql = ("INSERT INTO app.transfer_attempts (id, session_id, execution_record_id, outcome) "
           "VALUES (%s,%s,%s,'matched')")
    # No transfer start yet for B.
    fk_fail(conn, sql, (uid(), b, d[b]["exec"]))
    conn.execute("INSERT INTO app.transfer_starts (session_id, report_submission_id) "
                 "VALUES (%s,%s)", (b, d[b]["report"]))
    fk_fail(conn, sql, (uid(), b, d[a]["exec"]))   # A's execution record
    conn.execute(sql, (uid(), b, d[b]["exec"]))


# --- scoped lookups ------------------------------------------------------------------------

@pytest_asyncio.fixture
async def pool_env(fresh_lab_db):
    pool = make_pool(fresh_lab_db.url("lab_app"), max_size=2)
    await pool.open()
    try:
        yield fresh_lab_db, pool
    finally:
        await pool.close()


async def test_non_owned_and_nonexistent_lookups_are_indistinguishable(pool_env):
    db, pool = pool_env
    with db.connect("lab_app") as conn:
        a, b = new_session(conn), new_session(conn)
        rec_b = new_exec(conn, b)
    async with pool.connection() as conn:
        owned = await get_execution_record(conn, b, rec_b)
        foreign = await get_execution_record(conn, a, rec_b)
        missing = await get_execution_record(conn, a, uid())
    assert owned is not None and owned.id == rec_b
    assert foreign is None and missing is None

    repo = SessionScopedRepository(a)
    outcomes = []
    for row in (foreign, missing):
        with pytest.raises(NotFoundError) as exc:
            repo.require(row)
        outcomes.append((type(exc.value), exc.value.args, NOT_FOUND_STATUS, dict(NOT_FOUND_BODY)))
    assert outcomes[0] == outcomes[1]
    assert NOT_FOUND_STATUS == 404
    assert NOT_FOUND_BODY == {"detail": "Not found."}


def test_repository_requires_uuid_session_id():
    with pytest.raises(TypeError):
        SessionScopedRepository("not-a-uuid")  # type: ignore[arg-type]


# --- token hashing -------------------------------------------------------------------------

async def test_token_stored_only_as_sha256_hash(pool_env):
    db, pool = pool_env
    ctx, token = await SessionService(pool).create_session()
    with db.admin() as conn:
        (stored,) = conn.execute("SELECT token_hash FROM app.sessions WHERE id=%s",
                                 (ctx.session_id,)).fetchone()
        # The plaintext token and its raw bytes appear nowhere in the sessions table.
        dump = conn.execute("SELECT s::text FROM app.sessions s WHERE id=%s",
                            (ctx.session_id,)).fetchone()[0]
    raw = decode_token(token)
    assert bytes(stored) == hashlib.sha256(raw).digest()
    assert len(bytes(stored)) == 32
    assert bytes(stored) != raw
    assert token not in dump


# --- purge ---------------------------------------------------------------------------------

def test_purge_deletes_only_idle_sessions_and_cascades(fresh_lab_db):
    db = fresh_lab_db
    now = datetime.now(timezone.utc)
    with db.connect("lab_app") as conn:
        old = new_session(conn, now - timedelta(days=31))
        edge = new_session(conn, now - timedelta(days=29, hours=23))
        fresh = new_session(conn)
        for s in (old, edge, fresh):
            populate(conn, s)
        for t in OWNED_TABLES:
            assert count(conn, t, old) >= 1, t

    with db.connect("lab_maintenance") as conn:
        (deleted,) = conn.execute("SELECT app.purge_inactive_sessions(%s)",
                                  (now - timedelta(days=30),)).fetchone()
    assert deleted == 1

    with db.connect("lab_app") as conn:
        assert conn.execute("SELECT count(*) FROM app.sessions WHERE id=%s", (old,)).fetchone()[0] == 0
        for t in OWNED_TABLES:
            assert count(conn, t, old) == 0, t
        for s in (edge, fresh):
            assert conn.execute("SELECT count(*) FROM app.sessions WHERE id=%s", (s,)).fetchone()[0] == 1
            for t in OWNED_TABLES:
                assert count(conn, t, s) >= 1, t

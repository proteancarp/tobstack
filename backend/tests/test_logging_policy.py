"""Logging policy and error-body consistency (task 19.2; Requirements 14.12, 4.9, 4.10, 12.2, 12.4)."""
import logging
import re
from uuid import uuid4

import pytest
from app.config import Settings
from app.execution.executor import QueryExecutor
from app.execution.rate_limiter import SlidingWindowLimiter
from app.logging_policy import (SUPPRESSED, PolicyFilter, install_logging_policy, log_event,
                                session_ref)
from app.main import create_app
from app.sessions.repository_base import NOT_FOUND_BODY, NOT_FOUND_STATUS
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from psycopg import OperationalError
from pydantic import BaseModel
from fastapi.testclient import TestClient

ORIGIN = "https://lab.example"
GOOD = {"Origin": ORIGIN, "X-Tobstack-CSRF": "1", "Content-Type": "application/json"}
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
QUERY = "SELECT secret_marker FROM case_data.customers"
TOKEN = "A" * 43
DB_URL = "postgresql://lab_app:hunter2pw@db.internal:5432/tobstack"


@pytest.fixture(autouse=True)
def _policy():
    install_logging_policy()


def _text(caplog) -> str:
    return "\n".join(r.getMessage() for r in caplog.records)


def test_log_event_has_only_structured_fields(caplog):
    caplog.set_level(logging.INFO)
    sid = uuid4()
    log_event("execution", session_ref=session_ref(sid), outcome="success", duration_ms=12,
              sqlstate="57014")
    msg = _text(caplog)
    assert f"session_ref={session_ref(sid)}" in msg
    assert "outcome=success" in msg and "duration_ms=12" in msg and "sqlstate=57014" in msg
    assert str(sid) not in msg
    assert len(session_ref(sid)) == 12


def test_sensitive_values_are_redacted(caplog):
    caplog.set_level(logging.INFO)
    log = logging.getLogger("tobstack.test")
    sid = uuid4()
    log.info("cookie: __Host-tobstack_session=%s; other=1", TOKEN)
    log.info("got tobstack_session=%s", TOKEN)
    log.info("connect %s failed", DB_URL)
    log.info("opening password=hunter2pw")
    log.info("id %s", sid)
    log.info("hash %s", "ab" * 32)
    text = _text(caplog)
    for leaked in (TOKEN, "hunter2pw", "db.internal", str(sid), "ab" * 32):
        assert leaked not in text


def test_query_text_with_session_identifier_is_suppressed(caplog):
    caplog.set_level(logging.INFO)
    log = logging.getLogger("tobstack.test")
    log.info("run session_ref=%s sql=%s", "abc123abc123", QUERY)
    log.info("session %s ran %s", uuid4(), QUERY)
    text = _text(caplog)
    assert "secret_marker" not in text
    assert text.count(SUPPRESSED) == 2
    # Query text alone, without a session identifier, is not this policy's concern.
    assert PolicyFilter().filter(logging.LogRecord("x", 20, "", 0, "hello", None, None))


def test_exception_messages_do_not_reach_logs(caplog):
    caplog.set_level(logging.INFO)
    try:
        raise RuntimeError(f"boom {DB_URL}")
    except RuntimeError:
        logging.getLogger("tobstack.test").exception("failed")
    assert "hunter2pw" not in caplog.text and "Traceback" not in caplog.text


@pytest.mark.parametrize("outcome", ["success", "rejected", "rate_limited"])
async def test_executor_logs_only_structured_fields(caplog, outcome):
    caplog.set_level(logging.INFO)
    ex = QueryExecutor(None, None, SlidingWindowLimiter())

    async def _persist(*_a, **_k):
        return None

    async def _run(_sql):
        raise AssertionError("not executed")

    ex._persist = _persist
    sid = uuid4()
    sql = {"success": "DROP TABLE x", "rejected": QUERY + "; SELECT 2",
           "rate_limited": QUERY}[outcome]
    if outcome == "rate_limited":
        for _ in range(30):
            await ex._limiter.admit(sid)
    await ex.execute(sid, sql)
    text = _text(caplog)
    assert f"session_ref={session_ref(sid)}" in text
    assert "secret_marker" not in text and "DROP" not in text
    assert not UUID_RE.search(text) and str(sid) not in text


# ---- error bodies -------------------------------------------------------------------

class Payload(BaseModel):
    n: int


@pytest.fixture
def client():
    settings = Settings(app_env="test", allowed_origins=[ORIGIN], db_url_app=DB_URL,
                        db_url_learner_ro=DB_URL, db_url_reference_ro=DB_URL)
    app = create_app(verify_case_on_startup=False, settings=settings)

    @app.post("/t/validate")
    async def validate(body: Payload):
        return {"ok": True}

    @app.post("/t/404")
    async def nf():
        return JSONResponse(NOT_FOUND_BODY, status_code=NOT_FOUND_STATUS)

    @app.post("/t/409")
    async def conflict():
        return JSONResponse({"detail": "Transfer is locked."}, status_code=409)

    @app.post("/t/http")
    async def http_exc():
        raise HTTPException(503, "The service is temporarily unavailable. Please try again.")

    @app.post("/t/500")
    async def boom(request: Request):
        raise RuntimeError(f"secret {DB_URL} /srv/app/file.py")

    @app.post("/t/503")
    async def unavailable():
        raise OperationalError(f"could not connect to {DB_URL}")

    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


FORBIDDEN = ("Traceback", "hunter2pw", "postgresql://", "db.internal", "/srv/", ".py",
             "psycopg", "pydantic", "\"loc\"", "\"input\"")


def _check(r, status):
    assert r.status_code == status
    body = r.json()
    assert set(body) == {"detail"} and isinstance(body["detail"], str) and body["detail"]
    for word in FORBIDDEN:
        assert word not in r.text, word


def test_error_bodies_share_one_safe_shape(client):
    _check(client.post("/t/validate", headers=GOOD, json={"n": "not-int"}), 422)
    _check(client.post("/t/validate", headers=GOOD, content=b"{bad"), 422)
    _check(client.post("/t/404", headers=GOOD, json={}), 404)
    _check(client.post("/t/409", headers=GOOD, json={}), 409)
    _check(client.post("/t/http", headers=GOOD, json={}), 503)
    _check(client.post("/t/500", headers=GOOD, json={}), 500)
    _check(client.post("/t/503", headers=GOOD, json={}), 503)
    _check(client.post("/t/404", headers={**GOOD, "Origin": "https://evil.example"}, json={}), 403)
    _check(client.post("/t/validate", headers=GOOD, content=b"x" * 100_001), 413)
    _check(client.get("/no/such/route"), 404)


def test_not_found_body_unchanged(client):
    r = client.post("/t/404", headers=GOOD, json={})
    assert r.json() == NOT_FOUND_BODY and r.status_code == NOT_FOUND_STATUS


def test_unhandled_error_log_has_type_only(client, caplog):
    caplog.set_level(logging.INFO)
    client.post("/t/500", headers=GOOD, json={})
    assert "RuntimeError" in caplog.text
    assert "hunter2pw" not in caplog.text and "/srv/" not in caplog.text

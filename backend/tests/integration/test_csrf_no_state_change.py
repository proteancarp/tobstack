"""Rejected cross-site requests and GET requests change no state (task 8.5; Requirements 12.4, 14.2).

Runs the real app against a real database. Row counts are taken as admin before and
after each request. Depends on the routes added by task 9.1.
"""
from __future__ import annotations

import pytest
from app.case.seed import seed_if_empty
from app.config import Settings
from app.main import create_app
from fastapi.testclient import TestClient

ORIGIN = "https://lab.example"
GOOD = {"Origin": ORIGIN, "X-Tobstack-CSRF": "1", "Content-Type": "application/json"}
BODY = b'{"sql": "SELECT 1"}'

BAD_HEADER_SETS = {
    "no_csrf_header": {k: v for k, v in GOOD.items() if k != "X-Tobstack-CSRF"},
    "wrong_csrf_value": {**GOOD, "X-Tobstack-CSRF": "0"},
    "no_origin": {k: v for k, v in GOOD.items() if k != "Origin"},
    "evil_origin": {**GOOD, "Origin": "https://evil.example"},
    "null_origin": {**GOOD, "Origin": "null"},
    "text_plain": {**GOOD, "Content-Type": "text/plain"},
    "form": {**GOOD, "Content-Type": "application/x-www-form-urlencoded"},
}


@pytest.fixture
def env(fresh_lab_db):
    db = fresh_lab_db
    seed_if_empty(db.url("lab_migrator"))
    settings = Settings(app_env="test", allowed_origins=[ORIGIN],
                        db_url_app=db.url("lab_app"), db_url_learner_ro=db.url("lab_learner_ro"),
                        db_url_reference_ro=db.url("lab_reference_ro"))
    app = create_app(verify_case_on_startup=False, settings=settings, open_pools=True)
    with TestClient(app, raise_server_exceptions=False) as client:
        yield db, client


def _counts(db) -> dict[str, int]:
    with db.admin() as conn:
        tables = [r[0] for r in conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'app' AND tablename <> 'alembic_version' "
            "ORDER BY 1").fetchall()]
        return {t: conn.execute(f"SELECT count(*) FROM app.{t}").fetchone()[0] for t in tables}


@pytest.mark.parametrize("path", ["/api/session/bootstrap", "/api/queries"])
@pytest.mark.parametrize("name", sorted(BAD_HEADER_SETS))
def test_rejected_post_changes_nothing(env, path, name):
    db, client = env
    before = _counts(db)
    r = client.post(path, content=BODY, headers=BAD_HEADER_SETS[name])
    assert r.status_code == 403, f"{path} {name}: {r.status_code} {r.text}"
    assert "set-cookie" not in r.headers
    assert _counts(db) == before
    assert before["sessions"] == 0 and before["execution_records"] == 0


@pytest.mark.parametrize("path", ["/api/case/brief", "/api/case/schema", "/api/queries"])
def test_get_creates_no_session_and_no_records(env, path):
    db, client = env
    before = _counts(db)
    r = client.get(path, headers={"Origin": ORIGIN})
    # A GET without a session must never create state or a cookie.
    assert r.status_code == 200, f"{path} returned {r.status_code}"
    if path == "/api/queries":
        assert r.json() == {"items": []}
    assert "set-cookie" not in r.headers
    assert _counts(db) == before

"""Integration tests for app.transfer_starts integrity (task 1.5).

Self-contained fixtures: use TEST_ADMIN_DB_URL (a superuser URL; a fresh database is created
in that cluster) or start a throwaway postgres:16-alpine container. Skips when neither is
available. All inserts run as lab_app, the runtime role.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

import psycopg
import pytest
from psycopg import errors

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[3]
BACKEND = REPO / "backend"
BOOTSTRAP = REPO / "db" / "bootstrap"
PASSWORDS = {
    "migrator": "pw_migrator_test",
    "app": "pw_app_test",
    "learner": "pw_learner_test",
    "reference": "pw_reference_test",
    "maintenance": "pw_maintenance_test",
}


def _docker_available() -> bool:
    if not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "info"], capture_output=True).returncode == 0


def _wait_ready(url: str, timeout: float = 60) -> None:
    deadline = time.time() + timeout
    while True:
        try:
            with psycopg.connect(url, connect_timeout=3):
                return
        except psycopg.OperationalError:
            if time.time() > deadline:
                raise
            time.sleep(0.5)


def _with_db_and_user(url: str, dbname: str, user: str, password: str) -> str:
    parts = urlsplit(url)
    host = parts.hostname or "localhost"
    if parts.port:
        host = f"{host}:{parts.port}"
    netloc = f"{quote(user)}:{quote(password)}@{host}"
    return urlunsplit((parts.scheme, netloc, "/" + dbname, "", ""))


@pytest.fixture(scope="module")
def admin_url():
    env_url = os.environ.get("TEST_ADMIN_DB_URL")
    if env_url:
        yield env_url
        return
    if not _docker_available() or not shutil.which("psql"):
        pytest.skip("No TEST_ADMIN_DB_URL and Docker/psql unavailable")
    name = f"tobstack-test-{uuid.uuid4().hex[:8]}"
    run = subprocess.run(
        ["docker", "run", "-d", "--rm", "--name", name, "-e", "POSTGRES_PASSWORD=admin",
         "-p", "127.0.0.1::5432", "postgres:16-alpine"],
        capture_output=True, text=True)
    if run.returncode != 0:
        pytest.skip(f"Cannot start postgres container: {run.stderr.strip()}")
    try:
        port = subprocess.run(["docker", "port", name, "5432/tcp"], capture_output=True,
                              text=True, check=True).stdout.split(":")[-1].strip()
        url = f"postgresql://postgres:admin@127.0.0.1:{port}/postgres"
        _wait_ready(url)
        time.sleep(1)  # the official image restarts once after init
        _wait_ready(url)
        yield url
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


@pytest.fixture(scope="module")
def app_url(admin_url):
    if not shutil.which("psql"):
        pytest.skip("psql unavailable")
    dbname = f"lab_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{dbname}"')
    admin_db = _with_db_and_user(admin_url, dbname, urlsplit(admin_url).username or "postgres",
                                 urlsplit(admin_url).password or "")
    env = {**os.environ,
           "ADMIN_URL": admin_db,
           "LAB_MIGRATOR_PASSWORD": PASSWORDS["migrator"],
           "LAB_APP_PASSWORD": PASSWORDS["app"],
           "LAB_LEARNER_RO_PASSWORD": PASSWORDS["learner"],
           "LAB_REFERENCE_RO_PASSWORD": PASSWORDS["reference"],
           "LAB_MAINTENANCE_PASSWORD": PASSWORDS["maintenance"]}
    migrator_url = _with_db_and_user(admin_url, dbname, "lab_migrator", PASSWORDS["migrator"])
    app = _with_db_and_user(admin_url, dbname, "lab_app", PASSWORDS["app"])
    steps = [
        (["bash", str(BOOTSTRAP / "apply.sh"), "roles"], BACKEND, env),
        ([sys.executable, "-m", "alembic", "upgrade", "head"], BACKEND,
         {**env, "DB_URL_MIGRATOR": migrator_url}),
        (["bash", str(BOOTSTRAP / "apply.sh"), "grants"], BACKEND,
         {**env, "DB_URL_MIGRATOR": migrator_url}),
    ]
    for cmd, cwd, e in steps:
        r = subprocess.run(cmd, cwd=cwd, env=e, capture_output=True, text=True)
        assert r.returncode == 0, f"{cmd} failed:\n{r.stdout}\n{r.stderr}"
    yield app


@pytest.fixture
def conn(app_url):
    with psycopg.connect(app_url, autocommit=True) as c:
        yield c


def _session(conn) -> uuid.UUID:
    sid = uuid.uuid4()
    conn.execute("INSERT INTO app.sessions (id, token_hash) VALUES (%s, %s)",
                 (sid, os.urandom(32)))
    return sid


def _report(conn, session_id: uuid.UUID, outcome: str) -> uuid.UUID:
    rid = uuid.uuid4()
    if outcome == "matched":
        flags = (True, True)
    elif outcome == "figure_mismatch":
        flags = (False, True)
    else:
        raise ValueError(outcome)
    conn.execute(
        "INSERT INTO app.report_submissions (id, session_id, outcome, figure_matches, cause_matches)"
        " VALUES (%s, %s, %s, %s, %s)", (rid, session_id, outcome, *flags))
    return rid


def _start(conn, session_id, report_id, outcome=None):
    if outcome is None:
        conn.execute("INSERT INTO app.transfer_starts (session_id, report_submission_id)"
                     " VALUES (%s, %s)", (session_id, report_id))
    else:
        conn.execute("INSERT INTO app.transfer_starts (session_id, report_submission_id, report_outcome)"
                     " VALUES (%s, %s, %s)", (session_id, report_id, outcome))


def test_matched_report_of_same_session_succeeds(conn):
    sid = _session(conn)
    rid = _report(conn, sid, "matched")
    _start(conn, sid, rid)
    row = conn.execute("SELECT report_submission_id, report_outcome FROM app.transfer_starts"
                       " WHERE session_id = %s", (sid,)).fetchone()
    assert row == (rid, "matched")


def test_non_matched_report_reference_fails(conn):
    sid = _session(conn)
    rid = _report(conn, sid, "figure_mismatch")
    with pytest.raises(errors.ForeignKeyViolation):
        _start(conn, sid, rid)  # default outcome 'matched' has no such report row
    assert conn.execute("SELECT count(*) FROM app.transfer_starts WHERE session_id = %s",
                        (sid,)).fetchone()[0] == 0


def test_other_sessions_matched_report_fails(conn):
    owner = _session(conn)
    other = _session(conn)
    rid = _report(conn, owner, "matched")
    with pytest.raises(errors.ForeignKeyViolation):
        _start(conn, other, rid)
    assert conn.execute("SELECT count(*) FROM app.transfer_starts WHERE session_id = %s",
                        (other,)).fetchone()[0] == 0


def test_second_start_for_same_session_fails(conn):
    sid = _session(conn)
    first = _report(conn, sid, "matched")
    second = _report(conn, sid, "matched")
    _start(conn, sid, first)
    with pytest.raises(errors.UniqueViolation):
        _start(conn, sid, second)
    assert conn.execute("SELECT report_submission_id FROM app.transfer_starts"
                        " WHERE session_id = %s", (sid,)).fetchone()[0] == first


def test_non_matched_outcome_violates_check(conn):
    sid = _session(conn)
    rid = _report(conn, sid, "figure_mismatch")
    with pytest.raises(errors.CheckViolation):
        _start(conn, sid, rid, outcome="figure_mismatch")

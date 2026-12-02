"""Retention purge job.

Validates: Requirements 12.5
"""
import os
import subprocess
import sys
import uuid
from pathlib import Path

from app.maintenance.purge import run_purge

BACKEND_DIR = Path(__file__).resolve().parents[2]


def _make_sessions(lab_db, idles):
    ids = []
    with lab_db.connect("lab_app") as c:
        for idle in idles:
            sid = uuid.uuid4()
            c.execute("INSERT INTO sessions (id, token_hash, last_active_at) "
                      "VALUES (%s, %s, now() - %s::interval)", (sid, uuid.uuid4().bytes * 2, idle))
            c.execute("INSERT INTO consent_events (id, session_id, decision) VALUES (%s, %s, 'granted')",
                      (uuid.uuid4(), sid))
            ids.append(sid)
    return ids


def _remaining(lab_db, ids):
    with lab_db.connect("lab_app") as c:
        return {r[0] for r in c.execute("SELECT id FROM sessions WHERE id = ANY(%s)", (ids,))}


def test_run_purge_deletes_only_old_sessions_and_returns_count(lab_db):
    old1, old2, edge, fresh = _make_sessions(lab_db, ["31 days", "90 days", "29 days", "1 hour"])
    before = run_purge(lab_db.url("lab_maintenance"))
    assert before >= 2  # database may hold other idle sessions from sibling tests
    assert _remaining(lab_db, [old1, old2, edge, fresh]) == {edge, fresh}
    # Idempotent: nothing of ours left to delete.
    assert run_purge(lab_db.url("lab_maintenance")) == 0


def test_cli_exits_nonzero_without_url_and_succeeds_with_it(lab_db):
    env = {k: v for k, v in os.environ.items() if k != "DB_URL_MAINTENANCE"}
    cmd = [sys.executable, "-m", "app.maintenance.purge"]
    missing = subprocess.run(cmd, cwd=BACKEND_DIR, env=env, capture_output=True, text=True)
    assert missing.returncode != 0

    (old,) = _make_sessions(lab_db, ["45 days"])
    env["DB_URL_MAINTENANCE"] = lab_db.url("lab_maintenance")
    ok = subprocess.run(cmd, cwd=BACKEND_DIR, env=env, capture_output=True, text=True)
    assert ok.returncode == 0, ok.stderr
    assert "purged" in ok.stderr
    assert "pw-lab_maintenance" not in ok.stderr
    assert _remaining(lab_db, [old]) == set()

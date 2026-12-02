"""Shared integration-test infrastructure: a real PostgreSQL with the lab roles and migrations.

Source of PostgreSQL, in order:
  1. TEST_ADMIN_DB_URL: superuser URL to a running server (a fresh database is created on it).
  2. Docker: a throwaway postgres:16-alpine container on a random local port.
  3. Otherwise every test marked `integration` is skipped.

Also requires the `psql` client (the bootstrap scripts use psql meta-commands).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo

BACKEND_DIR = Path(__file__).resolve().parents[2]
BOOTSTRAP_DIR = BACKEND_DIR.parent / "db" / "bootstrap"

ROLES = ("lab_migrator", "lab_app", "lab_learner_ro", "lab_reference_ro", "lab_maintenance")
# Test-only throwaway passwords for a throwaway database.
ROLE_PASSWORDS = {r: f"pw-{r}-test" for r in ROLES}


def pytest_configure(config):
    config.addinivalue_line("markers", "integration: needs a real PostgreSQL")


def pytest_collection_modifyitems(config, items):
    for item in items:
        if "integration" in item.nodeid.split("::")[0].replace("\\", "/").split("/"):
            item.add_marker(pytest.mark.integration)


@dataclass
class LabDatabase:
    """A provisioned database: roles, migrations and grants applied."""
    admin_url: str      # superuser URL to the server's maintenance db
    dbname: str

    def url(self, role: str) -> str:
        info = conninfo_to_dict(self.admin_url)
        return (f"postgresql://{role}:{ROLE_PASSWORDS[role]}@{info.get('host', '127.0.0.1')}"
                f":{info.get('port', 5432)}/{self.dbname}")

    def admin(self) -> psycopg.Connection:
        return psycopg.connect(make_conninfo(self.admin_url, dbname=self.dbname), autocommit=True)

    def connect(self, role: str, autocommit: bool = True) -> psycopg.Connection:
        """A real login as `role` (so role-level settings such as search_path apply)."""
        return psycopg.connect(self.url(role), autocommit=autocommit)


def _run(cmd, **kw):
    res = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if res.returncode != 0:
        raise RuntimeError(f"{cmd[0]} failed:\n{res.stdout}\n{res.stderr}")
    return res


def provision_database(admin_url: str) -> LabDatabase:
    """Create a fresh database; apply 01_roles.sql, alembic upgrade head, 02_grants.sql."""
    dbname = f"lab_test_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{dbname}"')
    db = LabDatabase(admin_url=admin_url, dbname=dbname)
    info = conninfo_to_dict(admin_url)
    admin_db_url = (f"postgresql://{info['user']}:{info.get('password', '')}@{info.get('host', '127.0.0.1')}"
                    f":{info.get('port', 5432)}/{dbname}")
    pw = ROLE_PASSWORDS
    _run(["psql", admin_db_url, "-X", "-q", "-v", "ON_ERROR_STOP=1",
          "-v", f"migrator_pw={pw['lab_migrator']}", "-v", f"app_pw={pw['lab_app']}",
          "-v", f"learner_pw={pw['lab_learner_ro']}", "-v", f"reference_pw={pw['lab_reference_ro']}",
          "-v", f"maintenance_pw={pw['lab_maintenance']}", "-f", str(BOOTSTRAP_DIR / "01_roles.sql")])
    env = {**os.environ, "DB_URL_MIGRATOR": db.url("lab_migrator")}
    _run([sys.executable, "-m", "alembic", "-c", "alembic.ini", "upgrade", "head"],
         cwd=BACKEND_DIR, env=env)
    _run(["psql", db.url("lab_migrator"), "-X", "-q", "-v", "ON_ERROR_STOP=1",
          "-f", str(BOOTSTRAP_DIR / "02_grants.sql")])
    return db


@pytest.fixture(scope="session")
def pg_admin_url():
    """Superuser URL of a running PostgreSQL; skips when none is available."""
    if shutil.which("psql") is None:
        pytest.skip("psql client not installed")
    url = os.environ.get("TEST_ADMIN_DB_URL")
    if url:
        yield url
        return
    if shutil.which("docker") is None or subprocess.run(
            ["docker", "info"], capture_output=True).returncode != 0:
        pytest.skip("no TEST_ADMIN_DB_URL and Docker is not available")
    name = f"tobstack-test-pg-{uuid.uuid4().hex[:8]}"
    run = subprocess.run(
        ["docker", "run", "-d", "--rm", "--name", name, "-e", "POSTGRES_PASSWORD=postgres",
         "-p", "127.0.0.1::5432", "postgres:16-alpine"], capture_output=True, text=True)
    if run.returncode != 0:
        pytest.skip(f"cannot start postgres container: {run.stderr.strip()}")
    try:
        port = _run(["docker", "port", name, "5432/tcp"]).stdout.strip().splitlines()[0].rsplit(":", 1)[1]
        url = f"postgresql://postgres:postgres@127.0.0.1:{port}/postgres"
        deadline = time.time() + 60
        while True:
            try:
                psycopg.connect(url, connect_timeout=2).close()
                break
            except psycopg.OperationalError:
                if time.time() > deadline:
                    raise
                time.sleep(0.5)
        yield url
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


@pytest.fixture(scope="session")
def lab_db(pg_admin_url) -> LabDatabase:
    """Fresh, fully provisioned database shared by the session (treat as read-mostly)."""
    return provision_database(pg_admin_url)


@pytest.fixture
def fresh_lab_db(pg_admin_url) -> LabDatabase:
    """A separate freshly provisioned database for tests that need isolation."""
    return provision_database(pg_admin_url)


@contextmanager
def rolled_back(conn: psycopg.Connection):
    """Run statements in a transaction that is always rolled back."""
    conn.autocommit = False
    try:
        yield conn
    finally:
        conn.rollback()
        conn.autocommit = True

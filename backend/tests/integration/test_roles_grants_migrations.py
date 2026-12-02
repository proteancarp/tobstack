"""Integration tests for roles, grants and migrations (task 1.4).

Every role is tested through a real login connection so role-level settings
(search_path, default_transaction_read_only) apply.

Note on `app.alembic_version`: the Alembic version table lives in the `app` schema and is created
by lab_migrator, so it receives the same default privileges as every other app table (lab_app
SELECT and INSERT; no UPDATE or DELETE). It is therefore not an exception to the append-only
check and is included in the per-table loops below.

Validates: Requirements 4.3, 5.3, 9.5, 12.2, 12.4, 14.2, 14.6
"""
import uuid

import psycopg
import pytest
from psycopg import errors

CASE_TABLES = ["customers", "orders", "order_items", "refunds"]
DENIED = (errors.InsufficientPrivilege, errors.ReadOnlySqlTransaction)


def _app_tables(db):
    with db.admin() as c:
        return [r[0] for r in c.execute(
            "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'app' AND c.relkind IN ('r','p') ORDER BY 1")]


def _columns(db, table):
    with db.admin() as c:
        return [r[0] for r in c.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema='app' AND table_name=%s ORDER BY ordinal_position", (table,))]


def _rw(db, role):
    """Real login with the read-only default switched off, so privilege checks are what is tested."""
    c = db.connect(role)
    c.execute("SET default_transaction_read_only = off")
    return c


def _denied(conn, sql, params=None, expected=DENIED):
    with pytest.raises(expected):
        conn.execute(sql, params)


# ---------------------------------------------------------------- migrations

def test_app_table_inventory(lab_db):
    tables = set(_app_tables(lab_db))
    assert {"sessions", "execution_records", "reasoning_nodes", "reasoning_edges", "evidence_links",
            "assistance_records", "consent_events", "challenges", "report_submissions",
            "report_evidence", "report_hypotheses", "transfer_starts", "transfer_attempts",
            "alembic_version"} <= tables


def test_migrations_apply_to_fresh_database(fresh_lab_db):
    db = fresh_lab_db
    with db.admin() as c:
        case = {r[0] for r in c.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema='case_data'")}
        head = c.execute("SELECT version_num FROM app.alembic_version").fetchall()
    assert case == set(CASE_TABLES)
    assert len(head) == 1


def test_sessions_structure(lab_db):
    with lab_db.admin() as c:
        pk = [r[0] for r in c.execute(
            "SELECT a.attname FROM pg_index i JOIN pg_attribute a ON a.attrelid=i.indrelid "
            "AND a.attnum = ANY(i.indkey) WHERE i.indrelid='app.sessions'::regclass AND i.indisprimary")]
        cols = {r[0]: (r[1], r[2]) for r in c.execute(
            "SELECT column_name, is_nullable, data_type FROM information_schema.columns "
            "WHERE table_schema='app' AND table_name='sessions'")}
        uniq = [r[0] for r in c.execute(
            "SELECT a.attname FROM pg_index i JOIN pg_attribute a ON a.attrelid=i.indrelid "
            "AND a.attnum = ANY(i.indkey) WHERE i.indrelid='app.sessions'::regclass "
            "AND i.indisunique AND NOT i.indisprimary AND i.indnatts = 1")]
    assert pk == ["id"]
    assert cols["id"][1] == "uuid"
    assert cols["token_hash"] == ("NO", "bytea")
    assert "token_hash" in uniq
    assert not any("transfer" in name for name in cols)
    assert set(cols) == {"id", "token_hash", "created_at", "last_active_at"}


def test_purge_function_is_security_definer_with_pinned_search_path(lab_db):
    with lab_db.admin() as c:
        row = c.execute(
            "SELECT prosecdef, proconfig, pg_get_userbyid(proowner) FROM pg_proc "
            "WHERE oid = 'app.purge_inactive_sessions(timestamptz)'::regprocedure").fetchone()
    assert row[0] is True
    assert row[1] and any(s.startswith("search_path=") for s in row[1])
    assert row[2] == "lab_migrator"


# ---------------------------------------------------------------- role settings

def test_role_level_settings_apply_on_real_login(lab_db):
    expected = {"lab_learner_ro": ("case_data", "on"), "lab_reference_ro": ("case_data", "on"),
                "lab_app": ("app", "off")}
    for role, (path, ro) in expected.items():
        with lab_db.connect(role) as c:
            assert c.execute("SHOW search_path").fetchone()[0] == path
            assert c.execute("SHOW default_transaction_read_only").fetchone()[0] == ro
    with lab_db.admin() as c:
        assert c.execute("SELECT rolconnlimit FROM pg_roles WHERE rolname='lab_learner_ro'").fetchone()[0] == 10
        flags = c.execute(
            "SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls "
            "FROM pg_roles WHERE rolname LIKE 'lab\\_%'").fetchall()
    assert len(flags) == 5
    assert all(not any(f[1:]) for f in flags)


# ---------------------------------------------------------------- lab_learner_ro

def test_learner_can_select_case_tables_unqualified(lab_db):
    with lab_db.connect("lab_learner_ro") as c:
        for t in CASE_TABLES:
            c.execute(f"SELECT count(*) FROM {t}").fetchone()   # via pinned search_path


@pytest.mark.parametrize("table", ["sessions", "execution_records", "alembic_version"])
def test_learner_has_no_app_access(lab_db, table):
    with lab_db.connect("lab_learner_ro") as c:
        _denied(c, f"SELECT * FROM app.{table}", expected=errors.InsufficientPrivilege)
        _denied(c, f"INSERT INTO app.{table} DEFAULT VALUES", expected=errors.InsufficientPrivilege)


def test_learner_cannot_create_or_use_temp(lab_db):
    with _rw(lab_db, "lab_learner_ro") as c:
        _denied(c, "CREATE TEMP TABLE x (a int)", expected=errors.InsufficientPrivilege)
        _denied(c, "CREATE TABLE case_data.x (a int)", expected=errors.InsufficientPrivilege)
        _denied(c, "CREATE TABLE public.x (a int)", expected=errors.InsufficientPrivilege)
        _denied(c, "CREATE SCHEMA x", expected=errors.InsufficientPrivilege)


def test_learner_writes_fail_in_read_only_transaction(lab_db):
    with lab_db.connect("lab_learner_ro", autocommit=False) as c:
        assert c.execute("SHOW transaction_read_only").fetchone()[0] == "on"
        _denied(c, "INSERT INTO case_data.customers VALUES (999999, 'Consumer')")
        c.rollback()
        _denied(c, "UPDATE case_data.orders SET status = 'Completed'")
        c.rollback()
        _denied(c, "DELETE FROM case_data.refunds")
        c.rollback()
        _denied(c, "TRUNCATE case_data.order_items")


def test_learner_cannot_write_even_after_disabling_read_only(lab_db):
    with lab_db.connect("lab_learner_ro") as c:
        c.execute("SET default_transaction_read_only = off")
        _denied(c, "INSERT INTO case_data.customers VALUES (999999, 'Consumer')",
                expected=errors.InsufficientPrivilege)
        _denied(c, "UPDATE case_data.orders SET status = 'Completed'",
                expected=errors.InsufficientPrivilege)


def test_learner_cannot_escalate_or_sleep(lab_db):
    with _rw(lab_db, "lab_learner_ro") as c:
        _denied(c, "SET ROLE lab_app", expected=errors.InsufficientPrivilege)
        _denied(c, "SELECT pg_sleep(0)", expected=errors.InsufficientPrivilege)
        _denied(c, "DROP TABLE case_data.customers", expected=errors.InsufficientPrivilege)


# ---------------------------------------------------------------- lab_reference_ro

def test_reference_role_is_read_only_on_case_data(lab_db):
    with lab_db.connect("lab_reference_ro") as c:
        for t in CASE_TABLES:
            c.execute(f"SELECT count(*) FROM case_data.{t}").fetchone()
        _denied(c, "INSERT INTO case_data.customers VALUES (999999, 'Consumer')")
        _denied(c, "UPDATE case_data.orders SET status = 'Completed'")
        _denied(c, "DELETE FROM case_data.refunds")
    with _rw(lab_db, "lab_reference_ro") as c:
        _denied(c, "INSERT INTO case_data.customers VALUES (999999, 'Consumer')",
                expected=errors.InsufficientPrivilege)
        _denied(c, "DELETE FROM case_data.refunds", expected=errors.InsufficientPrivilege)
        _denied(c, "SELECT * FROM app.sessions", expected=errors.InsufficientPrivilege)
        _denied(c, "CREATE TEMP TABLE x (a int)", expected=errors.InsufficientPrivilege)
        _denied(c, "SELECT app.purge_inactive_sessions(now())", expected=errors.InsufficientPrivilege)


# ---------------------------------------------------------------- lab_app

def test_app_has_no_case_data_access(lab_db):
    with lab_db.connect("lab_app") as c:
        for t in CASE_TABLES:
            _denied(c, f"SELECT * FROM case_data.{t}", expected=errors.InsufficientPrivilege)
        _denied(c, "CREATE TABLE app.x (a int)", expected=errors.InsufficientPrivilege)
        _denied(c, "CREATE TEMP TABLE x (a int)", expected=errors.InsufficientPrivilege)
        _denied(c, "SELECT app.purge_inactive_sessions(now())", expected=errors.InsufficientPrivilege)


def test_app_privileges_per_catalog(lab_db):
    """Table-level and column-level privilege matrix for lab_app on every app table."""
    with lab_db.admin() as c:
        for table in _app_tables(lab_db):
            q = f"app.{table}"
            has = lambda p: c.execute("SELECT has_table_privilege('lab_app', %s, %s)", (q, p)).fetchone()[0]
            assert has("SELECT") and has("INSERT"), table
            for p in ("UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"):
                assert not has(p), f"{table}: lab_app must not have {p}"
            for col in _columns(lab_db, table):
                can = c.execute("SELECT has_column_privilege('lab_app', %s, %s, 'UPDATE')",
                                (q, col)).fetchone()[0]
                assert can == (table == "sessions" and col == "last_active_at"), f"{table}.{col}"


def test_app_update_and_delete_denied_on_every_table(lab_db):
    with lab_db.connect("lab_app") as c:
        for table in _app_tables(lab_db):
            for col in _columns(lab_db, table):
                if (table, col) == ("sessions", "last_active_at"):
                    continue
                _denied(c, f"UPDATE app.{table} SET {col} = {col}", expected=errors.InsufficientPrivilege)
            _denied(c, f"DELETE FROM app.{table}", expected=errors.InsufficientPrivilege)
            _denied(c, f"TRUNCATE app.{table}", expected=errors.InsufficientPrivilege)


def test_app_can_insert_session_and_touch_last_active_only(lab_db):
    sid = uuid.uuid4()
    with lab_db.connect("lab_app") as c:
        c.execute("INSERT INTO sessions (id, token_hash) VALUES (%s, %s)", (sid, uuid.uuid4().bytes * 2))
        c.execute("UPDATE sessions SET last_active_at = now() WHERE id = %s", (sid,))
        assert c.execute("SELECT count(*) FROM sessions WHERE id = %s", (sid,)).fetchone()[0] == 1
        _denied(c, "UPDATE sessions SET created_at = now() WHERE id = %s", (sid,),
                expected=errors.InsufficientPrivilege)
        _denied(c, "UPDATE sessions SET token_hash = '\\x00' WHERE id = %s", (sid,),
                expected=errors.InsufficientPrivilege)
        _denied(c, "DELETE FROM sessions WHERE id = %s", (sid,), expected=errors.InsufficientPrivilege)


# ---------------------------------------------------------------- lab_maintenance

def test_maintenance_can_only_execute_purge(lab_db):
    with lab_db.connect("lab_maintenance") as c:
        for t in CASE_TABLES:
            _denied(c, f"SELECT * FROM case_data.{t}", expected=errors.InsufficientPrivilege)
        for table in _app_tables(lab_db):
            _denied(c, f"SELECT * FROM app.{table}", expected=errors.InsufficientPrivilege)
            _denied(c, f"DELETE FROM app.{table}", expected=errors.InsufficientPrivilege)
        _denied(c, "CREATE TABLE app.x (a int)", expected=errors.InsufficientPrivilege)
        _denied(c, "CREATE TEMP TABLE x (a int)", expected=errors.InsufficientPrivilege)
        c.execute("SELECT app.purge_inactive_sessions(now() - interval '30 days')")


def test_purge_deletes_only_sessions_idle_past_cutoff_and_cascades(lab_db):
    old, fresh = uuid.uuid4(), uuid.uuid4()
    with lab_db.connect("lab_app") as c:
        for sid, idle in ((old, "40 days"), (fresh, "1 day")):
            c.execute("INSERT INTO sessions (id, token_hash, last_active_at) "
                      "VALUES (%s, %s, now() - %s::interval)", (sid, uuid.uuid4().bytes * 2, idle))
            c.execute("INSERT INTO consent_events (id, session_id, decision) VALUES (%s, %s, 'granted')",
                      (uuid.uuid4(), sid))
    with lab_db.connect("lab_maintenance") as c:
        c.execute("SELECT app.purge_inactive_sessions(now() - interval '30 days')")
    with lab_db.connect("lab_app") as c:
        remaining = {r[0] for r in c.execute("SELECT id FROM sessions WHERE id = ANY(%s)", ([old, fresh],))}
        consent = {r[0] for r in c.execute(
            "SELECT session_id FROM consent_events WHERE session_id = ANY(%s)", ([old, fresh],))}
    assert remaining == {fresh}
    assert consent == {fresh}


def test_public_has_no_privileges_on_new_objects(lab_db):
    with lab_db.admin() as c:
        for table in _app_tables(lab_db):
            assert not c.execute("SELECT has_table_privilege('public', %s, 'SELECT')",
                                 (f"app.{table}",)).fetchone()[0]
        assert not c.execute(
            "SELECT has_function_privilege('public', 'app.purge_inactive_sessions(timestamptz)', 'EXECUTE')"
        ).fetchone()[0]

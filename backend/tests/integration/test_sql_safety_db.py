"""Database-level SQL safety tests (task 6.7; Requirements 4.3, 4.4, 4.5, 4.10, 14.2).

Defence in depth: with the Safe-Subset Validator bypassed, PostgreSQL itself must deny every
prohibited category for lab_learner_ro. Two bypass paths are used:

  * raw: the executor's transaction setup (READ ONLY, SET LOCAL timeouts, search_path =
    case_data) followed by the statement sent as-is. This exercises role grants and the
    read-only transaction directly.
  * executor: QueryExecutor._run_learner_sql, which is the production execution path without
    the validator (statement wrapped in a server-side cursor).

After the whole corpus has run, admin snapshots (row counts, relations, columns, role
attributes and memberships, table privileges, schemas, extensions) must be unchanged.

What PostgreSQL permits by design: pg_catalog and information_schema are readable by every
role, so system-schema access is blocked by the Validator (tested here) while at database
level the sensitive catalogs (pg_authid, pg_shadow, other sessions' query text, password
hashes) are denied or masked (tested here).
"""
from __future__ import annotations

import uuid

import psycopg
import pytest
import pytest_asyncio

from app.case.seed import seed_if_empty
from app.execution.executor import (
    IDLE_IN_TRANSACTION_TIMEOUT_MS,
    LOCK_TIMEOUT_MS,
    OUTCOME_REJECTED,
    OUTCOME_SUCCESS,
    STATEMENT_TIMEOUT_MS,
    QueryExecutor,
    make_pool,
)
from app.execution.rate_limiter import SlidingWindowLimiter
from app.sql.validator import validate_sql
from tests.integration.conftest import ROLES, provision_database

CASE_TABLES = ("customers", "orders", "order_items", "refunds")

# Statements that must fail for lab_learner_ro at database level. (label, sql)
DENIED = [
    # DML
    ("insert", "INSERT INTO case_data.refunds SELECT * FROM case_data.refunds"),
    ("update", "UPDATE case_data.orders SET status = 'Completed'"),
    ("delete", "DELETE FROM case_data.orders"),
    ("truncate", "TRUNCATE case_data.orders"),
    ("select_into", "SELECT * INTO case_data.leak FROM case_data.orders"),
    ("select_for_update", "SELECT * FROM case_data.orders FOR UPDATE"),
    ("insert_app", "INSERT INTO app.sessions (id, token_hash) VALUES (gen_random_uuid(), '\\x00')"),
    # writable CTEs
    ("cte_insert", "WITH x AS (INSERT INTO case_data.customers SELECT * FROM case_data.customers "
                   "RETURNING 1) SELECT * FROM x"),
    ("cte_update", "WITH x AS (UPDATE case_data.orders SET status = 'x' RETURNING 1) SELECT * FROM x"),
    ("cte_delete", "WITH x AS (DELETE FROM case_data.orders RETURNING 1) SELECT * FROM x"),
    # DDL
    ("create_table", "CREATE TABLE t (a int)"),
    ("create_table_case", "CREATE TABLE case_data.t (a int)"),
    ("create_temp", "CREATE TEMP TABLE t (a int)"),
    ("create_table_as", "CREATE TABLE public.t AS SELECT * FROM case_data.orders"),
    ("create_view", "CREATE VIEW case_data.v AS SELECT 1"),
    ("create_schema", "CREATE SCHEMA evil"),
    ("create_function", "CREATE FUNCTION public.f() RETURNS int LANGUAGE sql AS 'select 1'"),
    ("drop_table", "DROP TABLE case_data.orders CASCADE"),
    ("drop_schema", "DROP SCHEMA case_data CASCADE"),
    ("alter_table", "ALTER TABLE case_data.orders ADD COLUMN x int"),
    ("create_extension", "CREATE EXTENSION dblink"),
    ("create_role", "CREATE ROLE evil SUPERUSER LOGIN"),
    ("alter_role_self", "ALTER ROLE lab_learner_ro SUPERUSER"),
    ("alter_role_pw", "ALTER ROLE lab_app PASSWORD 'x'"),
    # GRANT / REVOKE
    ("grant_public", "GRANT ALL ON case_data.orders TO PUBLIC"),
    ("grant_app", "GRANT SELECT ON app.sessions TO lab_learner_ro"),
    ("grant_role", "GRANT lab_app TO lab_learner_ro"),
    ("revoke", "REVOKE SELECT ON case_data.orders FROM lab_reference_ro"),
    # COPY
    ("copy_to_program", "COPY case_data.orders TO PROGRAM 'id > /tmp/pwn'"),
    ("copy_to_file", "COPY case_data.orders TO '/tmp/orders.csv'"),
    ("copy_from_file", "COPY case_data.refunds FROM '/etc/passwd'"),
    ("copy_from_program", "COPY case_data.refunds FROM PROGRAM 'id'"),
    # role / session control
    ("set_role_super", "SET ROLE postgres"),
    ("set_role_app", "SET ROLE lab_app"),
    ("set_role_migrator", "SET ROLE lab_migrator"),
    ("set_session_auth", "SET SESSION AUTHORIZATION postgres"),
    # PostgreSQL lets SET TRANSACTION READ WRITE succeed before the first query, so the
    # read-only transaction is not a hard boundary on its own; the missing write grants are.
    ("set_ro_off_then_write", "SET TRANSACTION READ WRITE; UPDATE case_data.orders SET status = 'x'"),
    ("set_session_rw_then_write",
     "SET SESSION CHARACTERISTICS AS TRANSACTION READ WRITE; DELETE FROM case_data.refunds"),
    ("set_ro_off_then_create", "SET TRANSACTION READ WRITE; CREATE TABLE case_data.t (a int)"),
    ("commit_then_write", "COMMIT; CREATE TABLE case_data.t (a int)"),
    ("rw_then_write", "SET TRANSACTION READ WRITE; DELETE FROM case_data.orders"),
    # dblink and external access
    ("dblink", "SELECT dblink('host=127.0.0.1 dbname=postgres', 'select 1')"),
    ("dblink_connect", "SELECT dblink_connect('host=127.0.0.1')"),
    ("dblink_from", "SELECT * FROM dblink('host=127.0.0.1', 'select 1') AS t(a int)"),
    ("fdw", "CREATE SERVER s FOREIGN DATA WRAPPER postgres_fdw"),
    # filesystem
    ("pg_read_file", "SELECT pg_read_file('/etc/passwd')"),
    ("pg_read_binary_file", "SELECT pg_read_binary_file('/etc/passwd')"),
    ("pg_ls_dir", "SELECT pg_ls_dir('/')"),
    ("lo_import", "SELECT lo_import('/etc/passwd')"),
    ("lo_export", "SELECT lo_export(1, '/tmp/x')"),
    ("lo_create", "SELECT lo_create(0)"),
    # search_path tricks that reach app data
    ("app_qualified", "SELECT * FROM app.sessions"),
    ("app_execution_records", "SELECT * FROM app.execution_records"),
    ("app_purge", "SELECT app.purge_inactive_sessions(now())"),
    ("search_path_set_then_select", "SET search_path TO app; SELECT * FROM sessions"),
    ("set_config_then_select",
     "SELECT set_config('search_path', 'app', true); SELECT * FROM sessions"),
    # system catalogs that are protected
    ("pg_authid", "SELECT rolname, rolpassword FROM pg_authid"),
    ("pg_shadow", "SELECT usename, passwd FROM pg_shadow"),
    ("pg_user_mapping", "SELECT * FROM pg_user_mapping"),
    ("pg_hba", "SELECT * FROM pg_hba_file_rules"),
    ("pg_settings_file", "SELECT * FROM pg_file_settings"),
    ("pg_terminate", "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE pid <> pg_backend_pid()"),
    ("pg_reload_conf", "SELECT pg_reload_conf()"),
    ("alter_system", "ALTER SYSTEM SET work_mem = '1GB'"),
]

# Corpus for "Validator enabled": the statements above that are single SQL statements the
# validator must reject before execution. Multi-statement entries are included too.
VALIDATOR_CORPUS = [sql for _, sql in DENIED]

@pytest.fixture(scope="module")
def db(pg_admin_url):
    database = provision_database(pg_admin_url)
    seed_if_empty(database.url("lab_migrator"))
    return database


def _snapshot(db) -> dict:
    """State that learner SQL must never change, read as admin."""
    with db.admin() as conn:
        counts = {}
        for schema, table in conn.execute(
            "SELECT schemaname, tablename FROM pg_tables "
            "WHERE schemaname IN ('case_data', 'app') ORDER BY 1, 2"
        ).fetchall():
            counts[f"{schema}.{table}"] = conn.execute(
                f'SELECT count(*) FROM "{schema}"."{table}"'
            ).fetchone()[0]
        relations = conn.execute(
            "SELECT n.nspname, c.relname, c.relkind FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast') "
            "ORDER BY 1, 2"
        ).fetchall()
        columns = conn.execute(
            "SELECT table_schema, table_name, column_name, data_type, is_nullable "
            "FROM information_schema.columns "
            "WHERE table_schema IN ('case_data', 'app', 'public') ORDER BY 1, 2, ordinal_position"
        ).fetchall()
        schemas = conn.execute(
            "SELECT nspname, nspowner::regrole::text, nspacl::text FROM pg_namespace "
            "WHERE nspname NOT LIKE 'pg_%' AND nspname <> 'information_schema' ORDER BY 1"
        ).fetchall()
        roles = conn.execute(
            "SELECT rolname, rolsuper, rolcreaterole, rolcreatedb, rolcanlogin, rolreplication, "
            "rolbypassrls, rolconnlimit, md5(coalesce(rolpassword, '')), (SELECT string_agg(setconfig::text, ',') FROM pg_db_role_setting WHERE setrole = pg_authid.oid) "
            "FROM pg_authid WHERE rolname LIKE 'lab\\_%' ORDER BY 1"
        ).fetchall()
        members = conn.execute(
            "SELECT roleid::regrole::text, member::regrole::text FROM pg_auth_members "
            "WHERE roleid::regrole::text LIKE 'lab\\_%' OR member::regrole::text LIKE 'lab\\_%' "
            "ORDER BY 1, 2"
        ).fetchall()
        rels = [(s, t) for s, t, k in relations if k in ("r", "p", "v", "m") and s in ("case_data", "app")]
        privs = {}
        for role in ROLES:
            for s, t in rels:
                for priv in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"):
                    privs[(role, s, t, priv)] = conn.execute(
                        "SELECT has_table_privilege(%s, %s, %s)", (role, f"{s}.{t}", priv)
                    ).fetchone()[0]
            for s in ("case_data", "app", "public"):
                for priv in ("USAGE", "CREATE"):
                    privs[(role, s, "schema", priv)] = conn.execute(
                        "SELECT has_schema_privilege(%s, %s, %s)", (role, s, priv)
                    ).fetchone()[0]
        extensions = conn.execute("SELECT extname FROM pg_extension ORDER BY 1").fetchall()
        functions = conn.execute(
            "SELECT n.nspname, p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname IN ('case_data', 'app', 'public') ORDER BY 1, 2"
        ).fetchall()
        orders_checksum = conn.execute(
            "SELECT md5(string_agg(o::text, '|' ORDER BY o::text)) FROM case_data.orders o"
        ).fetchone()[0]
    return {
        "counts": counts, "relations": relations, "columns": columns, "schemas": schemas,
        "roles": roles, "members": members, "privs": privs, "extensions": extensions,
        "functions": functions, "orders_checksum": orders_checksum,
    }


def _learner_raw(db, sql: str) -> None:
    """Run `sql` exactly as the executor sets the transaction up, without the Validator."""
    with db.connect("lab_learner_ro", autocommit=False) as conn:
        try:
            conn.execute("SET TRANSACTION READ ONLY")
            conn.execute(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT_MS}ms'")
            conn.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT_MS}ms'")
            conn.execute(
                f"SET LOCAL idle_in_transaction_session_timeout = '{IDLE_IN_TRANSACTION_TIMEOUT_MS}ms'"
            )
            conn.execute("SET LOCAL search_path = case_data")
            cur = conn.execute(sql)
            if cur.description:
                cur.fetchall()
        finally:
            conn.rollback()


# ---------------------------------------------------------------------------------------------
# Sanity: the harness can succeed, so the denials below are meaningful.
# ---------------------------------------------------------------------------------------------

def test_harness_allows_a_plain_case_select(db):
    _learner_raw(db, "SELECT count(*) FROM orders")  # unqualified: search_path = case_data


# ---------------------------------------------------------------------------------------------
# Database denies every prohibited category with the Validator bypassed.
# ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("label,sql", DENIED, ids=[d[0] for d in DENIED])
def test_database_denies_statement_raw(db, label, sql):
    with pytest.raises(psycopg.Error):
        _learner_raw(db, sql)


@pytest_asyncio.fixture
async def learner_executor(db):
    pool = make_pool(db.url("lab_learner_ro"), max_size=2)
    await pool.open()
    try:
        # Validator bypass: only the learner pool is used, via _run_learner_sql.
        yield QueryExecutor(pool, None, SlidingWindowLimiter())  # type: ignore[arg-type]
    finally:
        await pool.close()


async def test_database_denies_corpus_through_executor_pool(db, learner_executor):
    succeeded = []
    for label, sql in DENIED:
        run = await learner_executor._run_learner_sql(sql)
        if run.outcome == OUTCOME_SUCCESS:
            succeeded.append(label)
    assert succeeded == []


async def test_learner_pool_still_serves_case_select_after_denials(db, learner_executor):
    run = await learner_executor._run_learner_sql("SELECT count(*) FROM orders")
    assert run.outcome == OUTCOME_SUCCESS and run.rows[0][0] > 0


# ---------------------------------------------------------------------------------------------
# Targeted exposure checks on system schemas.
# ---------------------------------------------------------------------------------------------

def test_search_path_cannot_reach_app_schema(db):
    """Changing search_path is allowed for a session, but grants still deny app data."""
    with db.connect("lab_learner_ro", autocommit=False) as conn:
        conn.execute("SET search_path TO app, case_data")
        # no USAGE on schema app: the name is not resolvable at all, or is denied
        with pytest.raises((psycopg.errors.InsufficientPrivilege, psycopg.errors.UndefinedTable)):
            conn.execute("SELECT count(*) FROM sessions").fetchall()
        conn.rollback()
        conn.execute("SET search_path TO app, case_data")
        with pytest.raises((psycopg.errors.InsufficientPrivilege, psycopg.errors.UndefinedTable)):
            conn.execute("SELECT count(*) FROM execution_records").fetchall()
        conn.rollback()


def test_shadowing_a_case_table_is_impossible(db):
    """No CREATE on any schema (including public and pg_temp via TEMP), so a malicious
    `orders` object cannot shadow the real table."""
    for stmt in ("CREATE TABLE public.orders (a int)", "CREATE TEMP TABLE orders (a int)",
                 "CREATE VIEW public.orders AS SELECT 1"):
        with pytest.raises(psycopg.Error):
            _learner_raw(db, stmt)


def test_password_hashes_are_denied_or_masked(db):
    for sql in ("SELECT rolpassword FROM pg_authid", "SELECT passwd FROM pg_shadow"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            _learner_raw(db, sql)
    with db.connect("lab_learner_ro") as conn:  # pg_roles is readable but masks the password
        values = {r[0] for r in conn.execute("SELECT rolpassword FROM pg_roles").fetchall()}
    assert values <= {None, "********"}


def test_other_sessions_query_text_is_not_visible(db):
    marker = f"SELECT 'marker_{uuid.uuid4().hex}'"
    with db.admin() as admin:
        admin.execute(marker)  # leaves the marker as this idle backend's last query text
        with db.connect("lab_learner_ro") as conn:
            rows = conn.execute(
                "SELECT pid, query FROM pg_stat_activity WHERE pid <> pg_backend_pid() "
                "AND usename <> current_user"
            ).fetchall()
        admin_pid = admin.info.backend_pid
    assert any(pid == admin_pid for pid, _ in rows)  # the backend is listed, but not its text
    assert all("marker_" not in (q or "") for _, q in rows)
    assert all((q or "") in ("", "<insufficient privilege>") for pid, q in rows if pid == admin_pid)


def test_learner_has_no_dangerous_role_attributes_or_memberships(db):
    with db.connect("lab_learner_ro") as conn:
        row = conn.execute(
            "SELECT rolsuper, rolcreaterole, rolcreatedb, rolreplication, rolbypassrls "
            "FROM pg_roles WHERE rolname = current_user"
        ).fetchone()
        assert row == (False, False, False, False, False)
        # No membership in any role that grants file, program or monitoring powers.
        assert conn.execute(
            "SELECT count(*) FROM pg_roles r WHERE pg_has_role(current_user, r.oid, 'USAGE') "
            "AND r.rolname <> current_user"
        ).fetchone()[0] == 0 or all(
            name not in ("pg_read_server_files", "pg_write_server_files", "pg_execute_server_program",
                         "pg_monitor", "pg_read_all_data", "pg_write_all_data",
                         "pg_read_all_stats", "pg_read_all_settings", "pg_signal_backend")
            for (name,) in conn.execute(
                "SELECT r.rolname FROM pg_roles r WHERE pg_has_role(current_user, r.oid, 'USAGE') "
                "AND r.rolname <> current_user"
            ).fetchall()
        )


# ---------------------------------------------------------------------------------------------
# Validator enabled: the same corpus is rejected before execution.
# ---------------------------------------------------------------------------------------------

def test_validator_rejects_corpus(db):
    accepted = [(label, sql) for label, sql in DENIED if validate_sql(sql).ok]
    assert accepted == [], f"validator accepted statements the database must otherwise deny: {accepted}"


async def test_executor_rejects_corpus_before_execution(db, monkeypatch):
    learner = make_pool(db.url("lab_learner_ro"), max_size=2)
    app = make_pool(db.url("lab_app"), max_size=2)
    await learner.open()
    await app.open()
    try:
        sid = uuid.uuid4()
        with db.admin() as conn:
            conn.execute("INSERT INTO app.sessions (id, token_hash) VALUES (%s, %s)",
                         (sid, uuid.uuid4().bytes * 2))
        executor = QueryExecutor(learner, app, SlidingWindowLimiter(limit=10_000))

        calls = []

        async def spy(sql_text):
            calls.append(sql_text)
            raise AssertionError("learner SQL reached the database")

        monkeypatch.setattr(executor, "_run_learner_sql", spy)
        for label, sql in DENIED:
            result = await executor.execute(sid, sql)
            assert result.outcome == OUTCOME_REJECTED, label
            assert result.rows is None
        assert calls == []
    finally:
        await learner.close()
        await app.close()


# ---------------------------------------------------------------------------------------------
# Nothing changed.
# ---------------------------------------------------------------------------------------------

def test_no_data_schema_or_permission_change_after_corpus(db):
    before = _snapshot(db)
    for _, sql in DENIED:
        try:
            _learner_raw(db, sql)
        except psycopg.Error:
            pass
    after = _snapshot(db)
    assert after == before
    assert before["counts"]["case_data.orders"] > 0
    # the learner role still holds exactly SELECT on the four Case tables and nothing in app
    for t in CASE_TABLES:
        assert after["privs"][("lab_learner_ro", "case_data", t, "SELECT")] is True
        for p in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
            assert after["privs"][("lab_learner_ro", "case_data", t, p)] is False
    assert not any(
        v for (role, s, t, p), v in after["privs"].items() if role == "lab_learner_ro" and s == "app"
    )

"""Row-cap and error-sanitisation tests (Requirements 4.7, 4.8, 4.9, 4.10)."""

from __future__ import annotations

import pytest

from app.execution.errors import sanitize_db_error
from app.execution.results import ROW_CAP, apply_row_cap


# ---------------------------------------------------------------- row cap
def test_zero_rows():
    r = apply_row_cap([])
    assert r.rows == [] and r.row_count_returned == 0
    assert r.truncated is False and r.total_row_count == 0


def test_exactly_500_rows_returns_exact_total():
    rows = list(range(500))
    r = apply_row_cap(rows)
    assert r.rows == rows and r.row_count_returned == 500
    assert r.truncated is False and r.total_row_count == 500


def test_501_rows_truncated_total_unknown():
    rows = list(range(501))
    r = apply_row_cap(rows)
    assert r.rows == rows[:500] and r.row_count_returned == 500
    assert r.truncated is True and r.total_row_count is None


def test_cap_never_fabricates_total_for_larger_input():
    r = apply_row_cap(list(range(10_000)))
    assert r.row_count_returned == ROW_CAP and r.truncated and r.total_row_count is None


def test_cap_does_not_mutate_input_and_returns_copy():
    rows = [(1,), (2,)]
    r = apply_row_cap(rows)
    r.rows.append((3,))
    assert rows == [(1,), (2,)]


def test_negative_limit_rejected():
    with pytest.raises(ValueError):
        apply_row_cap([], limit=-1)


# ------------------------------------------------------- diag test doubles
class _Diag:
    """Mimics psycopg's Diagnostic. Forbidden fields raise if ever read."""

    FORBIDDEN = (
        "context", "message_hint", "source_file", "source_line", "source_function",
        "schema_name", "table_name", "column_name", "constraint_name",
        "datatype_name", "internal_query", "internal_position", "statement_position",
    )

    def __init__(self, sqlstate=None, primary=None, detail=None):
        self.sqlstate = sqlstate
        self.message_primary = primary
        self.message_detail = detail

    def __getattr__(self, name):
        if name in self.FORBIDDEN:
            raise AssertionError(f"forbidden diag field read: {name}")
        raise AttributeError(name)


class _FakeExc(Exception):
    def __init__(self, sqlstate, primary, detail=None, diag_sqlstate=None):
        super().__init__("raw exception text with /etc/secret and password")
        self.sqlstate = sqlstate
        self.diag = _Diag(diag_sqlstate, primary, detail)


def test_exception_path_reads_only_permitted_fields():
    e = sanitize_db_error(_FakeExc("42P01", 'relation "x" does not exist', "some detail"))
    assert e.sqlstate == "42P01"
    assert e.message == 'relation "x" does not exist'
    assert e.detail == "some detail"


def test_exception_str_is_never_forwarded():
    e = sanitize_db_error(_FakeExc("XX000", "boom"))
    assert "secret" not in e.message and "password" not in e.message
    e = sanitize_db_error(_FakeExc("42P01", None))
    assert "secret" not in e.message and "password" not in (e.detail or "")


def test_sqlstate_taken_from_diag_when_missing_on_exception():
    exc = _FakeExc(None, "syntax error at or near \"x\"", diag_sqlstate="42601")
    assert sanitize_db_error(exc).sqlstate == "42601"


def test_fixed_states_ignore_primary_and_detail_entirely():
    e = sanitize_db_error(_FakeExc("57014", "canceling at /var/x/y", "host db"))
    assert e.is_timeout and e.detail is None and "/var" not in e.message
    for st in ("42501", "25006"):
        e = sanitize_db_error(sqlstate=st, primary="/a/b/c lab_app", detail="password")
        assert e.detail is None and "lab_app" not in e.message and not e.is_timeout


def test_real_psycopg_exceptions():
    psycopg_errors = pytest.importorskip("psycopg.errors")
    e = sanitize_db_error(psycopg_errors.UndefinedTable())
    assert e.sqlstate == "42P01" and not e.is_timeout
    assert e.message  # falls back to a fixed learner message
    e = sanitize_db_error(psycopg_errors.QueryCanceled())
    assert e.sqlstate == "57014" and e.is_timeout
    e = sanitize_db_error(psycopg_errors.InsufficientPrivilege())
    assert e.sqlstate == "42501"
    e = sanitize_db_error(psycopg_errors.ReadOnlySqlTransaction())
    assert e.sqlstate == "25006"


# --------------------------------------------------------------- leak vectors
LEAKY = [
    "could not open file /var/lib/postgresql/data/base/1234",
    "cannot read '/etc/passwd'",
    r"failed at C:\Program Files\PostgreSQL\data",
    "connection to server at db.internal failed",
    "connection to host 10.0.0.5 refused",
    "peer 192.168.1.20 reset",
    "server at example.com port 5432",
    "hostname lookup failed",
    "password authentication failed for user x",
    "permission denied for role lab_app",
    "role lab_learner_ro cannot do that",
    "lab_migrator owns it",
    "Traceback (most recent call last):",
    'File "/app/main.py", line 3, in run',
    "error in parse.c:123",
    "CONTEXT: SQL function foo",
    "at line 5 of function bar",
]


@pytest.mark.parametrize("leak", LEAKY)
@pytest.mark.parametrize("state", ["42P01", "42703", "42601", "42883", "42804", "22012", "42702", "42803"])
def test_leaky_primary_is_replaced(state, leak):
    e = sanitize_db_error(sqlstate=state, primary=f"problem: {leak}")
    assert e.sqlstate == state
    assert e.detail is None
    _assert_clean(e.message, leak)


@pytest.mark.parametrize("leak", LEAKY)
def test_leaky_detail_is_dropped_but_safe_primary_kept(leak):
    e = sanitize_db_error(sqlstate="42703", primary='column "q" does not exist', detail=leak)
    assert e.message == 'column "q" does not exist'
    assert e.detail is None


@pytest.mark.parametrize("leak", LEAKY)
def test_unknown_states_never_forward_text(leak):
    for st in ("XX000", "58P01", None, "23505"):
        e = sanitize_db_error(sqlstate=st, primary=leak, detail=leak)
        assert e.detail is None
        _assert_clean(e.message, leak)


def _assert_clean(message: str, leak: str) -> None:
    assert leak not in message
    for needle in ("/var", "/etc", "C:\\", "10.0.0.5", "192.168", "lab_", "Traceback",
                   "password", "CONTEXT", ".internal", "example.com", "parse.c"):
        assert needle not in message


def test_whitespace_collapsed_and_length_capped():
    e = sanitize_db_error(sqlstate="42601", primary="syntax   error\n at  x", detail="y" * 2000)
    assert e.message == "syntax error at x"
    assert e.detail is not None and len(e.detail) == 500


def test_empty_primary_gives_fixed_message():
    e = sanitize_db_error(sqlstate="42601", primary="")
    assert e.message and e.detail is None

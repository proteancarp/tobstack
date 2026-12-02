from app.execution.errors import sanitize_db_error
from app.execution.results import apply_row_cap


def test_row_cap_boundaries():
    r = apply_row_cap(list(range(500)))
    assert (r.row_count_returned, r.truncated, r.total_row_count) == (500, False, 500)
    r = apply_row_cap(list(range(501)))
    assert (r.row_count_returned, r.truncated, r.total_row_count) == (500, True, None)
    assert apply_row_cap([]).total_row_count == 0


def test_fixed_states():
    e = sanitize_db_error(sqlstate="57014", primary="canceling statement")
    assert e.is_timeout and "No partial" in e.message
    assert "permission" in sanitize_db_error(sqlstate="42501", primary="x").message
    assert "read-only" in sanitize_db_error(sqlstate="25006", primary="x").message


def test_primary_message_forwarded_for_undefined_table():
    e = sanitize_db_error(sqlstate="42P01", primary='relation "foo" does not exist', detail="d")
    assert e.message == 'relation "foo" does not exist' and e.detail == "d"


def test_unsafe_primary_and_detail_are_dropped():
    e = sanitize_db_error(sqlstate="42601", primary='could not open "/var/lib/postgresql/data/x"')
    assert "/var/lib" not in e.message
    e = sanitize_db_error(sqlstate="42703", primary="column x does not exist", detail="host db.internal")
    assert e.detail is None


def test_unknown_state_is_generic():
    e = sanitize_db_error(sqlstate="XX000", primary="internal at /srv/app/x.c:12")
    assert "/srv" not in e.message and e.sqlstate == "XX000"

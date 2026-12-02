"""API integration tests for the playable slice (task 9.4).

Real app, real PostgreSQL, httpx ASGI transport.

**Validates: Requirements 1.3, 1.4, 1.5, 1.6, 1.7, 4.1, 4.7, 4.9, 4.11, 4.12, 5.4, 7.1, 12.4, 12.7**
"""
from __future__ import annotations

import httpx
import pytest
import pytest_asyncio
from app.case.check import verify_case
from app.case.seed import seed_if_empty
from app.config import Settings
from app.execution.executor import make_pool
from app.execution.rate_limiter import SlidingWindowLimiter
from app.main import create_app

ORIGIN = "https://lab.example"
HDR = {"Origin": ORIGIN, "X-Tobstack-CSRF": "1", "Content-Type": "application/json"}
COOKIE = "__Host-tobstack_session"
AUDIT_OUTCOMES = {"No_Findings", "Findings", "Inconclusive", "Unsupported"}


class FakeClock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


class Env:
    def __init__(self, db, app, client, figures, clock):
        self.db, self.app, self.client, self.figures, self.clock = db, app, client, figures, clock

    def counts(self) -> dict[str, int]:
        with self.db.admin() as conn:
            return {t: conn.execute(f"SELECT count(*) FROM app.{t}").fetchone()[0]
                    for t in ("sessions", "execution_records")}

    async def run(self, sql: str, client: httpx.AsyncClient | None = None) -> dict:
        r = await (client or self.client).post("/api/queries", headers=HDR, json={"sql_text": sql})
        assert r.status_code == 200, r.text
        return r.json()


@pytest_asyncio.fixture
async def env(fresh_lab_db):
    db = fresh_lab_db
    seed_if_empty(db.url("lab_migrator"))
    figures = verify_case(db.url("lab_reference_ro"))
    settings = Settings(app_env="test", allowed_origins=[ORIGIN],
                        db_url_app=db.url("lab_app"), db_url_learner_ro=db.url("lab_learner_ro"),
                        db_url_reference_ro=db.url("lab_reference_ro"))
    pools = {"app_pool": make_pool(db.url("lab_app"), max_size=4),
             "learner_pool": make_pool(db.url("lab_learner_ro"), max_size=4),
             "reference_pool": make_pool(db.url("lab_reference_ro"), max_size=2)}
    for p in pools.values():
        await p.open()
    app = create_app(verify_case_on_startup=False, settings=settings, open_pools=False, **pools)
    clock = FakeClock()
    try:
        async with app.router.lifespan_context(app):
            # Inject a small fake-clock limiter and a short statement timeout.
            app.state.executor._limiter = SlidingWindowLimiter(clock=clock, limit=5)
            app.state.executor._statement_timeout_ms = 100
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                         base_url=ORIGIN) as client:
                r = await client.post("/api/session/bootstrap", headers=HDR)
                assert r.status_code == 200
                yield Env(db, app, client, figures, clock)
    finally:
        for p in pools.values():
            await p.close()


async def test_bootstrap_sets_cookie_and_reuses_session(env):
    with env.db.admin() as conn:
        assert conn.execute("SELECT count(*) FROM app.sessions").fetchone()[0] == 1
    assert COOKIE in env.client.cookies
    r = await env.client.post("/api/session/bootstrap", headers=HDR)
    assert r.json() == {"new_session": False, "notice": None}
    assert env.counts()["sessions"] == 1


async def test_invalid_cookie_creates_new_session_with_notice(env):
    async with httpx.AsyncClient(transport=env.client._transport, base_url=ORIGIN) as c:
        before = env.counts()["sessions"]
        r = await c.post("/api/session/bootstrap", headers={**HDR, "Cookie": f"{COOKIE}=garbage"})
        body = r.json()
        assert body["new_session"] is True and "earlier work is not available" in body["notice"]
        assert COOKIE in r.headers["set-cookie"]
        assert env.counts()["sessions"] == before + 1
        # Missing cookie behaves the same.
        r = await c.post("/api/session/bootstrap", headers={**HDR, "Cookie": ""})
        assert r.json()["new_session"] is True


async def test_brief_content_and_no_secrets(env):
    r = await env.client.get("/api/case/brief")
    assert r.status_code == 200
    brief = r.json()
    low = r.text.lower()
    assert "reconciliation" not in low and "discrepancy" not in low
    for secret in (env.figures.reconciliation_minor_units, env.figures.discrepancy_minor_units):
        assert str(secret) not in r.text
    assert brief["business_rules"]
    assert any("Completed" in rule for rule in brief["business_rules"])
    assert "USD" in brief["currency_note"] and "cents" in brief["currency_note"].lower()
    assert brief["finance_dispute"]


async def test_schema_lists_tables_columns_and_descriptions(env):
    r = await env.client.get("/api/case/schema")
    tables = {t["name"]: t for t in r.json()["tables"]}
    cols = {t: {c["name"] for c in v["columns"]} for t, v in tables.items()}
    assert cols == {
        "customers": {"customer_id", "customer_segment"},
        "orders": {"order_id", "customer_id", "status"},
        "order_items": {"order_item_id", "order_id", "quantity", "unit_price_minor_units",
                        "discount_minor_units"},
        "refunds": {"refund_id", "order_id", "status", "amount_minor_units"},
    }
    desc = {(t, c["name"]): c["description"] for t, v in tables.items() for c in v["columns"]}
    for value in ("Completed", "Cancelled", "Pending", "Failed"):
        assert value in desc[("orders", "status")]
    for value in ("Completed", "Pending", "Rejected", "Cancelled"):
        assert value in desc[("refunds", "status")]
    for value in ("Consumer", "Business", "Wholesale"):
        assert value in desc[("customers", "customer_segment")]
    assert "NULL" in desc[("order_items", "discount_minor_units")]
    for t in tables.values():
        assert t["description"]
        for c in t["columns"]:
            assert c["data_type"] and c["description"] and isinstance(c["nullable"], bool)


async def test_query_success_returns_real_rows_and_audit(env):
    q = await env.run("SELECT customer_segment FROM customers LIMIT 3")
    assert q["outcome"] == "success" and q["columns"] == ["customer_segment"]
    assert len(q["rows"]) == 3 and q["truncated"] is False
    assert q["audit"]["outcome"] in AUDIT_OUTCOMES


async def test_query_truncation_reports_unknown_total(env):
    q = await env.run("SELECT a.order_id FROM orders a CROSS JOIN orders b LIMIT 600")
    assert q["outcome"] == "success" and len(q["rows"]) == 500
    assert q["truncated"] is True and q["total_row_count_known"] is False
    assert q["total_row_count"] is None
    assert q["truncation_message"] == "Showing first 500 rows. Total row count unknown."


async def test_query_error_is_learner_safe(env):
    q = await env.run("SELECT 1/0 FROM customers LIMIT 1")
    assert q["outcome"] == "error" and q["error_message"]
    assert q["rows"] is None or q["rows"] == []
    assert "Traceback" not in q["error_message"] and "/home" not in q["error_message"]
    assert q["audit"]["outcome"] in AUDIT_OUTCOMES


async def test_query_timeout_returns_no_rows(env):
    q = await env.run("SELECT count(*) FROM order_items a CROSS JOIN order_items b "
                      "CROSS JOIN order_items c CROSS JOIN order_items d")
    assert q["outcome"] == "timeout" and q["error_message"]
    assert not q["rows"]
    assert q["audit"]["outcome"] in AUDIT_OUTCOMES


async def test_query_rejection_and_unsupported_audit(env):
    q = await env.run("DELETE FROM orders")
    assert q["outcome"] == "rejected" and q["error_message"]
    assert q["audit"]["outcome"] == "Unsupported"
    with env.db.admin() as conn:
        assert conn.execute("SELECT count(*) FROM case_data.orders").fetchone()[0] > 0


async def test_rate_limit_response_and_history_lists_every_attempt(env):
    ids = [(await env.run("SELECT customer_id FROM customers LIMIT 1"))["id"] for _ in range(4)]
    ids.append((await env.run("DELETE FROM orders"))["id"])  # rejected but admitted: 5th
    before = env.counts()["execution_records"]
    limited = await env.run("SELECT customer_id FROM customers LIMIT 1")
    assert limited["outcome"] == "rate_limited"
    assert limited["retry_after_s"] >= 1 and limited["error_message"]
    assert limited["audit"]["outcome"] in AUDIT_OUTCOMES
    assert not limited["rows"]
    assert env.counts()["execution_records"] == before + 1
    ids.append(limited["id"])
    # Limited attempts do not extend the window: waiting retry_after readmits.
    for _ in range(3):
        assert (await env.run("SELECT 1 FROM customers LIMIT 1"))["outcome"] == "rate_limited"
    env.clock.t += limited["retry_after_s"]
    again = await env.run("SELECT customer_id FROM customers LIMIT 1")
    assert again["outcome"] == "success"

    hist = (await env.client.get("/api/queries?limit=100")).json()["items"]
    assert len(hist) == 10
    assert [h["id"] for h in hist][:6] == ids
    assert [h["outcome"] for h in hist][4:6] == ["rejected", "rate_limited"]
    assert all(h["audit"]["outcome"] in AUDIT_OUTCOMES for h in hist)
    detail = (await env.client.get(f"/api/queries/{limited['id']}")).json()
    assert detail["outcome"] == "rate_limited" and detail["retry_after_s"] == limited["retry_after_s"]


async def test_missing_csrf_header_refused_and_changes_nothing(env):
    before = env.counts()
    h = {k: v for k, v in HDR.items() if k != "X-Tobstack-CSRF"}
    r = await env.client.post("/api/queries", headers=h, json={"sql_text": "SELECT 1"})
    assert r.status_code == 403
    r = await env.client.post("/api/session/bootstrap", headers=h)
    assert r.status_code == 403
    assert env.counts() == before


async def test_oversize_body_returns_413_unrecorded_and_never_reaches_limiter(env):
    calls = 0
    limiter = env.app.state.executor._limiter
    original = limiter.admit

    async def spy(session_id):
        nonlocal calls
        calls += 1
        return await original(session_id)

    limiter.admit = spy
    before = env.counts()
    body = b'{"sql_text": "SELECT ' + b"1" * 100_001 + b'"}'
    r = await env.client.post("/api/queries", headers=HDR, content=body)
    assert r.status_code == 413
    assert calls == 0
    assert env.counts() == before
    # The window is untouched: a normal submission is admitted and counted once.
    assert (await env.run("SELECT customer_id FROM customers LIMIT 1"))["outcome"] == "success"
    assert calls == 1


async def test_over_length_sql_reaches_limiter_and_is_recorded(env):
    q = await env.run("SELECT " + "1" * 20_001)
    assert q["outcome"] == "rejected" and q["audit"]["outcome"] == "Unsupported"
    assert env.counts()["execution_records"] == 1


async def test_non_owned_and_nonexistent_query_ids_give_identical_404(env):
    q = await env.run("SELECT customer_id FROM customers LIMIT 1")
    async with httpx.AsyncClient(transport=env.client._transport, base_url=ORIGIN) as other:
        await other.post("/api/session/bootstrap", headers=HDR)
        a = await other.get(f"/api/queries/{q['id']}")
        b = await other.get("/api/queries/00000000-0000-0000-0000-000000000000")
        c = await other.get("/api/queries/not-a-uuid")
        assert a.status_code == b.status_code == c.status_code == 404
        assert a.content == b.content == c.content
        assert (await other.get("/api/queries")).json() == {"items": []}
    # No cookie at all: same 404.
    async with httpx.AsyncClient(transport=env.client._transport, base_url=ORIGIN) as anon:
        d = await anon.get(f"/api/queries/{q['id']}")
        assert d.status_code == 404 and d.content == a.content


async def test_get_endpoints_have_no_side_effects(env):
    before = env.counts()
    async with httpx.AsyncClient(transport=env.client._transport, base_url=ORIGIN) as anon:
        for path in ("/api/case/brief", "/api/case/schema", "/api/queries"):
            r = await anon.get(path)
            assert r.status_code == 200 and "set-cookie" not in r.headers
    assert env.counts() == before

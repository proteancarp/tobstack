"""Smoke test for the minimal API slice (task 9.1); full API tests are task 9.4.

**Validates: Requirements 1.1, 1.3, 1.4, 1.5, 1.6, 1.7, 4.1, 5.4, 5.5, 7.4**
"""
from __future__ import annotations

import httpx
import pytest_asyncio
from app.case.check import verify_case
from app.case.seed import seed_if_empty
from app.config import Settings
from app.execution.executor import make_pool
from app.main import create_app

ORIGIN = "https://lab.example"
HDR = {"Origin": ORIGIN, "X-Tobstack-CSRF": "1", "Content-Type": "application/json"}


@pytest_asyncio.fixture
async def api(fresh_lab_db):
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
    try:
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                         base_url=ORIGIN) as client:
                yield client, figures
    finally:
        for p in pools.values():
            await p.close()


async def test_slice_flow(api):
    client, figures = api

    # GETs never create sessions or cookies; history is empty without a session.
    r = await client.get("/api/queries")
    assert r.status_code == 200 and r.json() == {"items": []}
    assert "set-cookie" not in r.headers
    assert (await client.get("/api/queries/00000000-0000-0000-0000-000000000000")).status_code == 404

    # Bootstrap creates a session and cookie; CSRF header is required.
    assert (await client.post("/api/session/bootstrap", headers={"Origin": ORIGIN})).status_code == 403
    r = await client.post("/api/session/bootstrap", headers=HDR)
    assert r.status_code == 200 and r.json()["new_session"] is True
    assert "__Host-tobstack_session" in r.headers["set-cookie"]
    r = await client.post("/api/session/bootstrap", headers=HDR)
    assert r.json() == {"new_session": False, "notice": None}

    # Brief: dashboard figure shown; Reconciliation and Discrepancy never present.
    r = await client.get("/api/case/brief")
    assert r.status_code == 200
    brief = r.json()
    assert isinstance(brief["dashboard_figure_minor_units"], int)
    assert brief["business_rules"] and "USD" in brief["currency_note"]
    flat = r.text.lower()
    assert "reconciliation" not in flat and "discrepancy" not in flat
    assert brief["dashboard_figure_minor_units"] != figures.reconciliation_minor_units
    for secret in (figures.reconciliation_minor_units, figures.discrepancy_minor_units):
        assert str(secret) not in r.text

    # Schema.
    r = await client.get("/api/case/schema")
    tables = {t["name"]: t for t in r.json()["tables"]}
    assert set(tables) == {"customers", "orders", "order_items", "refunds"}
    disc = next(c for c in tables["order_items"]["columns"] if c["name"] == "discount_minor_units")
    assert disc["nullable"] is True and "NULL" in disc["description"]

    # Query, history, detail.
    r = await client.post("/api/queries", headers=HDR,
                          json={"sql_text": "SELECT customer_segment FROM customers LIMIT 3"})
    assert r.status_code == 200
    q = r.json()
    assert q["outcome"] == "success" and q["columns"] == ["customer_segment"] and len(q["rows"]) == 3
    assert q["audit"]["outcome"] in {"No_Findings", "Findings", "Inconclusive"}
    bad = await client.post("/api/queries", headers=HDR, json={"sql_text": "DELETE FROM orders"})
    assert bad.json()["outcome"] == "rejected" and bad.json()["audit"]["outcome"] == "Unsupported"

    hist = (await client.get("/api/queries")).json()["items"]
    assert [h["id"] for h in hist] == [q["id"], bad.json()["id"]]
    one = await client.get(f"/api/queries/{q['id']}")
    assert one.status_code == 200 and one.json()["rows"] == q["rows"]

    # Another session cannot see it; 404 is identical to a nonexistent id.
    other = httpx.AsyncClient(transport=client._transport, base_url=ORIGIN)
    async with other:
        await other.post("/api/session/bootstrap", headers=HDR)
        a = await other.get(f"/api/queries/{q['id']}")
        b = await other.get("/api/queries/00000000-0000-0000-0000-000000000000")
        assert a.status_code == b.status_code == 404 and a.json() == b.json()
        assert (await other.get("/api/queries")).json() == {"items": []}

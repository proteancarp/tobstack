"""API integration tests for the reasoning endpoints (task 11.2).

**Validates: Requirements 6.1, 6.2, 6.3, 6.4, 6.5, 6.7, 6.9**
"""
from __future__ import annotations

import uuid
from contextlib import asynccontextmanager

import httpx
import pytest_asyncio
from app.case.seed import seed_if_empty
from app.config import Settings
from app.execution.executor import make_pool
from app.main import create_app

ORIGIN = "https://lab.example"
HDR = {"Origin": ORIGIN, "X-Tobstack-CSRF": "1", "Content-Type": "application/json"}
HYP = {"claim": "Refunds fan out", "rationale": "Totals too high", "confidence": "Medium"}


class Env:
    def __init__(self, db, app):
        self.db, self.app = db, app

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url=ORIGIN)

    @asynccontextmanager
    async def session_client(self):
        async with self.client() as c:
            assert (await c.post("/api/session/bootstrap", headers=HDR)).status_code == 200
            yield c

    def session_count(self) -> int:
        with self.db.admin() as conn:
            return conn.execute("SELECT count(*) FROM app.sessions").fetchone()[0]


@pytest_asyncio.fixture
async def env(fresh_lab_db):
    db = fresh_lab_db
    seed_if_empty(db.url("lab_migrator"))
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
            yield Env(db, app)
    finally:
        for p in pools.values():
            await p.close()


async def _run_query(c) -> str:
    r = await c.post("/api/queries", headers=HDR,
                     json={"sql_text": "SELECT count(*) FROM case_data.orders"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


async def test_full_flow(env):
    async with env.session_client() as c:
        r = await c.post("/api/hypotheses", headers=HDR, json=HYP)
        assert r.status_code == 200, r.text
        h1 = r.json()
        assert h1["status"] == "Open"
        rec = await _run_query(c)

        r = await c.post(f"/api/hypotheses/{h1['id']}/evidence", headers=HDR,
                         json={"execution_record_ids": [rec], "note": "count looks off"})
        assert r.status_code == 200, r.text
        link_id = r.json()["links"][0]["id"]

        r = await c.post(f"/api/hypotheses/{h1['id']}/status", headers=HDR,
                         json={"status": "Falsified", "evidence_link_ids": [link_id],
                               "interpretation": "Counts match, so not this"})
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "Falsified"

        r = await c.post(f"/api/hypotheses/{h1['id']}/branch", headers=HDR,
                         json={"claim": "Different cause", "rationale": "Try joins",
                               "confidence": "Low"})
        assert r.status_code == 200, r.text
        assert r.json()["node_type"] == "branch"

        r = await c.post("/api/hypotheses", headers=HDR, json=HYP)
        h2 = r.json()
        r = await c.post(f"/api/hypotheses/{h2['id']}/evidence", headers=HDR,
                         json={"execution_record_ids": [rec], "note": "supports"})
        lid2 = r.json()["links"][0]["id"]
        r = await c.post(f"/api/hypotheses/{h2['id']}/status", headers=HDR,
                         json={"status": "Supported", "evidence_link_ids": [lid2],
                               "interpretation": "Fan-out confirmed"})
        assert r.status_code == 200, r.text

        r = await c.post(f"/api/hypotheses/{h1['id']}/revise", headers=HDR,
                         json={"claim": "Revised", "rationale": "r", "confidence": "High"})
        assert r.status_code == 200, r.text

        g = (await c.get("/api/reasoning-graph")).json()
        by_id = {n["id"]: n for n in g["nodes"]}
        assert by_id[h1["id"]]["current_status"] == "Revised"
        assert by_id[h2["id"]]["current_status"] == "Supported"
        assert by_id[h1["id"]]["evidence_links"][0]["execution_record_id"] == rec
        assert {e["relationship"] for e in g["edges"]} >= {
            "falsified_by", "supported_by", "branched_from", "revised_from"}


async def test_status_without_evidence_is_422_with_message(env):
    async with env.session_client() as c:
        h = (await c.post("/api/hypotheses", headers=HDR, json=HYP)).json()
        r = await c.post(f"/api/hypotheses/{h['id']}/status", headers=HDR,
                         json={"status": "Supported", "evidence_link_ids": [],
                               "interpretation": "because"})
        assert r.status_code == 422
        assert "Evidence is required" in r.json()["detail"]
        r = await c.post("/api/hypotheses", headers=HDR, json={**HYP, "confidence": "Huge"})
        assert r.status_code == 422
        assert "Confidence" in r.json()["detail"]


async def test_cross_session_ids_match_nonexistent_404(env):
    async with env.session_client() as a, env.session_client() as b:
        h = (await a.post("/api/hypotheses", headers=HDR, json=HYP)).json()
        rec_a = await _run_query(a)
        rec_b = await _run_query(b)

        async def probe(path, body):
            r = await b.post(path, headers=HDR, json=body)
            return r.status_code, r.json()

        ghost = str(uuid.uuid4())
        ev = {"execution_record_ids": [rec_b], "note": "n"}
        assert await probe(f"/api/hypotheses/{h['id']}/evidence", ev) == \
            await probe(f"/api/hypotheses/{ghost}/evidence", ev)
        st = {"status": "Supported", "evidence_link_ids": [], "interpretation": "x"}
        assert await probe(f"/api/hypotheses/{h['id']}/status", st) == \
            await probe(f"/api/hypotheses/{ghost}/status", st)
        assert await probe(f"/api/hypotheses/{h['id']}/revise", HYP) == \
            await probe(f"/api/hypotheses/{ghost}/revise", HYP)
        assert await probe(f"/api/hypotheses/{h['id']}/branch", HYP) == \
            await probe(f"/api/hypotheses/{ghost}/branch", HYP)
        code, _ = await probe(f"/api/hypotheses/{h['id']}/branch", HYP)
        assert code == 404

        # Own hypothesis but another session's execution record -> same 404 as a ghost record.
        mine = (await b.post("/api/hypotheses", headers=HDR, json=HYP)).json()
        p1 = f"/api/hypotheses/{mine['id']}/evidence"
        r1 = await probe(p1, {"execution_record_ids": [rec_a], "note": "n"})
        r2 = await probe(p1, {"execution_record_ids": [ghost], "note": "n"})
        assert r1 == r2 and r1[0] == 404

        # Bad uuid also gives the same 404.
        assert await probe("/api/hypotheses/not-a-uuid/revise", HYP) == \
            await probe(f"/api/hypotheses/{ghost}/revise", HYP)


async def test_get_graph_without_session_creates_none(env):
    before = env.session_count()
    async with env.client() as c:
        r = await c.get("/api/reasoning-graph")
        assert r.status_code == 200
        assert r.json() == {"nodes": [], "edges": []}
    assert env.session_count() == before


async def test_post_requires_csrf_header(env):
    async with env.session_client() as c:
        r = await c.post("/api/hypotheses", headers={"Origin": ORIGIN,
                                                     "Content-Type": "application/json"},
                         json=HYP)
        assert r.status_code == 403

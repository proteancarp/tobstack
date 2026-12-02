"""API integration tests for the report endpoints (task 16.3).

**Validates: Requirements 10.1, 10.2, 10.4, 10.5, 10.6, 10.7, 10.11**
"""
from __future__ import annotations

import uuid

import pytest
from app.case import reveal
from app.report.models import DISTRACTOR_IDS, ROOT_CAUSE_ID
from tests.integration.test_api_reasoning import HDR, HYP, env  # noqa: F401

RECON, DISC = 4242420, 31337


@pytest.fixture(autouse=True)
def figures():
    reveal.load_figures(reveal.RevealedFigures(RECON, DISC))
    yield
    reveal.clear_figures()


async def _rec(c) -> str:
    r = await c.post("/api/queries", headers=HDR,
                     json={"sql_text": "SELECT count(*) FROM case_data.orders"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _body(rec, cause=ROOT_CAUSE_ID, figure=RECON):
    return {"selected_cause": cause, "explanation": "why", "supporting_execution_ids": [rec],
            "corrected_figure_minor_units": figure,
            "distractor_evidence": {d: {"execution_id": rec, "note": "ruled out"}
                                    for d in DISTRACTOR_IDS}}


def _count(env_, ) -> int:  # noqa: F811
    with env_.db.admin() as conn:
        return conn.execute("SELECT count(*) FROM app.report_submissions").fetchone()[0]


async def test_candidates_list_reveals_nothing(env):  # noqa: F811
    async with env.client() as c:
        r = await c.get("/api/report/candidates")
    j = r.json()
    assert r.status_code == 200 and env.session_count() == 0
    assert ROOT_CAUSE_ID in [x["id"] for x in j["causes"]] and len(j["causes"]) == 6
    assert set(j["distractor_ids"]) == set(DISTRACTOR_IDS)
    assert set(j["causes"][0]) == {"id", "label"}


async def test_no_session_latest_and_export_404_no_session_created(env):  # noqa: F811
    async with env.client() as c:
        a = await c.get("/api/report/latest")
        b = await c.get("/api/report/latest/export")
    assert a.status_code == b.status_code == 404 and a.json() == b.json()
    assert env.session_count() == 0


async def test_flow_incomplete_mismatch_match_and_export(env):  # noqa: F811
    async with env.session_client() as c:
        rec = await _rec(c)
        r = await c.post("/api/report", headers=HDR, json=_body(rec))
        assert r.status_code == 200
        j = r.json()
        assert j["outcome"] == "rejected_incomplete"
        assert [m["code"] for m in j["missing_items"]] == ["hypothesis"]
        assert j["revealed"] is None and _count(env) == 1

        await c.post("/api/hypotheses", headers=HDR, json=HYP)
        j = (await c.post("/api/report", headers=HDR, json=_body(rec, figure=1))).json()
        assert j["outcome"] == "figure_mismatch"
        assert j["figure_matches"] is False and j["cause_matches"] is True
        j = (await c.post("/api/report", headers=HDR,
                          json=_body(rec, cause="null_discount"))).json()
        assert j["outcome"] == "cause_mismatch"
        j = (await c.post("/api/report", headers=HDR,
                          json=_body(rec, cause="null_discount", figure=2))).json()
        assert j["outcome"] == "both_mismatch"
        for text in ((await c.get("/api/report/latest")).text,
                     (await c.get("/api/report/latest/export")).text):
            assert str(RECON) not in text and str(DISC) not in text

        j = (await c.post("/api/report", headers=HDR, json=_body(rec))).json()
        assert j["outcome"] == "matched"
        assert j["revealed"] == {"reconciliation_minor_units": RECON,
                                 "discrepancy_minor_units": DISC}
        assert j["assistance"]["transfer_level"] == "Not_Attempted"
        assert len(j["evidence"]) == 1 + len(DISTRACTOR_IDS)
        assert (await c.get("/api/report/latest")).json()["id"] == j["id"]
        ex = await c.get("/api/report/latest/export")
        assert ex.headers["content-type"].startswith("text/plain")
        assert f"Reconciliation: {RECON} cents" in ex.text and f"Discrepancy: {DISC} cents" in ex.text
        assert _count(env) == 5


async def test_missing_distractor_named(env):  # noqa: F811
    async with env.session_client() as c:
        rec = await _rec(c)
        await c.post("/api/hypotheses", headers=HDR, json=HYP)
        b = _body(rec)
        del b["distractor_evidence"]["null_discount"]
        j = (await c.post("/api/report", headers=HDR, json=b)).json()
        assert j["outcome"] == "rejected_incomplete"
        assert "distractor:null_discount" in [m["code"] for m in j["missing_items"]]


async def test_non_integer_figure_422_nothing_recorded(env):  # noqa: F811
    async with env.session_client() as c:
        rec = await _rec(c)
        for bad in (12.5, "100", True):
            r = await c.post("/api/report", headers=HDR, json=_body(rec, figure=bad))
            assert r.status_code == 422, bad
        b = _body(rec)
        b["distractor_evidence"]["bogus"] = {"execution_id": rec, "note": "x"}
        assert (await c.post("/api/report", headers=HDR, json=b)).status_code == 422
    assert _count(env) == 0


async def test_foreign_and_ghost_execution_ids_identical_404(env):  # noqa: F811
    async with env.session_client() as a, env.session_client() as b:
        await b.post("/api/hypotheses", headers=HDR, json=HYP)
        rec_a, rec_b = await _rec(a), await _rec(b)
        out = []
        for rid in (rec_a, str(uuid.uuid4()), "not-a-uuid"):
            r = await b.post("/api/report", headers=HDR, json=_body(rid))
            out.append((r.status_code, r.json()))
        assert out[0] == out[1] == out[2] and out[0][0] == 404
        r = await b.post("/api/report", headers=HDR,
                         json={**_body(rec_b), "supporting_execution_ids": [rec_a]})
        assert r.status_code == 404
    assert _count(env) == 0


async def test_report_session_isolation_and_csrf(env):  # noqa: F811
    async with env.session_client() as a:
        rec = await _rec(a)
        await a.post("/api/report", headers=HDR, json=_body(rec))
        bad = {k: v for k, v in HDR.items() if k != "X-Tobstack-CSRF"}
        assert (await a.post("/api/report", headers=bad, json=_body(rec))).status_code == 403
    async with env.session_client() as b:
        assert (await b.get("/api/report/latest")).status_code == 404
    assert _count(env) == 1

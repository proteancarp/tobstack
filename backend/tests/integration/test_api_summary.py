"""API integration tests for GET /api/summary (task 19.1).

**Validates: Requirements 9.11, 10.12, 11.12, 13.4**
"""
from __future__ import annotations

import json

import pytest
from app.case.check import verify_and_cache
from app.case.reveal import clear_figures, clear_segment_reference
from tests.integration.test_api_reasoning import HDR, HYP, _run_query, env  # noqa: F401
from tests.integration.test_api_transfer import _insert_report
from tests.integration.test_transfer_service_smoke import ANSWER_SQL


@pytest.fixture(autouse=True)
def reference(env):  # noqa: F811
    verify_and_cache(env.db.url("lab_reference_ro"))
    yield
    clear_figures()
    clear_segment_reference()


async def test_no_session_defaults_and_none_created(env):  # noqa: F811
    async with env.client() as c:
        r = await c.get("/api/summary")
    assert r.status_code == 200
    j = r.json()
    assert j["timeline"] == [] and j["hypothesis_count"] == 0
    assert j["falsified_count"] == 0 and j["revised_count"] == 0
    assert j["investigation"]["level"] == "Unaided"
    assert j["transfer"] == {"level": "Not_Attempted", "level_label": "Not attempted",
                             "hints": [], "outcome": "not_attempted", "attempt_count": None}
    assert j["report_outcome"] is None
    assert env.session_count() == 0


async def test_timeline_counts_and_not_attempted(env):  # noqa: F811
    async with env.session_client() as c:
        h1 = (await c.post("/api/hypotheses", headers=HDR, json=HYP)).json()
        rec = await _run_query(c)
        link = (await c.post(f"/api/hypotheses/{h1['id']}/evidence", headers=HDR,
                             json={"execution_record_ids": [rec], "note": "n"})).json()["links"][0]
        await c.post(f"/api/hypotheses/{h1['id']}/status", headers=HDR,
                     json={"status": "Falsified", "evidence_link_ids": [link["id"]],
                           "interpretation": "no"})
        await c.post(f"/api/hypotheses/{h1['id']}/branch", headers=HDR,
                     json={"claim": "Other", "rationale": "r", "confidence": "Low"})
        await c.post(f"/api/hypotheses/{h1['id']}/revise", headers=HDR,
                     json={"claim": "Revised", "rationale": "r", "confidence": "High"})
        await c.post("/api/hints", headers=HDR, json={"phase": "investigation", "stage": "brief"})
        j = (await c.get("/api/summary")).json()
    assert [e["kind"] for e in j["timeline"]] == ["created", "falsified", "branched", "revised"]
    assert j["timeline"][1]["claim"] == HYP["claim"]
    assert j["hypothesis_count"] == 2 and j["falsified_count"] == 1 and j["revised_count"] == 1
    assert j["investigation"]["level"] == "Light" and len(j["investigation"]["hints"]) == 1
    assert j["transfer"]["level"] == "Not_Attempted"
    assert j["transfer"]["level_label"] == "Not attempted"
    assert j["transfer"]["hints"] == [] and j["transfer"]["outcome"] == "not_attempted"
    assert "Unaided" not in json.dumps(j["transfer"])


async def test_transfer_in_progress_then_matched_and_no_figures(env):  # noqa: F811
    async with env.session_client() as c:
        _insert_report(env, "matched")
        assert (await c.post("/api/transfer/start", headers=HDR, json={})).status_code == 200
        await c.post("/api/hints", headers=HDR, json={"phase": "transfer", "stage": "transfer"})
        j = (await c.get("/api/summary")).json()
        assert j["report_outcome"] == "matched"
        assert j["transfer"]["level"] == "Light" and j["transfer"]["outcome"] == "in_progress"
        assert j["transfer"]["attempt_count"] == 0 and len(j["transfer"]["hints"]) == 1
        assert j["investigation"]["hints"] == []

        r = await c.post("/api/transfer/answer", headers=HDR, json={"sql": ANSWER_SQL})
        assert r.json()["outcome"] == "matched", r.text
        j = (await c.get("/api/summary")).json()
        assert j["transfer"]["outcome"] == "matched" and j["transfer"]["attempt_count"] == 1
    assert "reconciliation" not in json.dumps(j).lower()
    assert "discrepancy" not in json.dumps(j).lower()

"""API integration tests for consent and challenge endpoints (task 14.4).

**Validates: Requirements 8.3, 8.4, 8.5, 8.12, 8.17, 8.18, 12.8**
"""
from __future__ import annotations

import uuid

from app.case import reveal
from app.prosecutor.fake import FakeAdapter
from tests.integration.test_api_reasoning import HDR, HYP, env, _run_query  # noqa: F401

AI_Q = {"challenge_kind": "evidence_interpretation",
        "question": "Which of your results shows each refund only once?",
        "evidence_refs": [{"type": "hypothesis", "id": "H1"},
                          {"type": "execution_record", "id": "E1"}]}


async def _node_with_evidence(c) -> str:
    h = (await c.post("/api/hypotheses", headers=HDR, json=HYP)).json()
    rec = await _run_query(c)
    r = await c.post(f"/api/hypotheses/{h['id']}/evidence", headers=HDR,
                     json={"execution_record_ids": [rec], "note": "n"})
    assert r.status_code == 200, r.text
    return h["id"]


def _enable_ai(env, adapter):  # noqa: F811
    env.app.state.settings = env.app.state.settings.model_copy(update={"ai_prosecutor_enabled": True})
    env.app.state.ai_adapter = adapter


async def test_get_consent_creates_no_session_and_has_notice(env):  # noqa: F811
    async with env.client() as c:
        r = await c.get("/api/consent")
    assert r.status_code == 200
    j = r.json()
    assert j["state"] == "not_given" and j["ai_available"] is False
    n = j["notice"]
    assert n["what_is_sent"] and "external AI provider" in n["recipient"]
    assert "Nothing is sent before you consent" in n["statement"]
    assert env.session_count() == 0


async def test_record_decisions(env):  # noqa: F811
    async with env.session_client() as c:
        for decision, state in (("grant", "granted"), ("decline", "declined"),
                                ("withdraw", "withdrawn"), ("grant", "granted")):
            r = await c.post("/api/consent", headers=HDR, json={"decision": decision})
            assert r.status_code == 200 and r.json()["state"] == state
            assert (await c.get("/api/consent")).json()["state"] == state
        assert (await c.post("/api/consent", headers=HDR, json={"decision": "x"})).status_code == 422


async def test_challenge_is_scripted_with_flag_off(env):  # noqa: F811
    async with env.session_client() as c:
        nid = await _node_with_evidence(c)
        r = await c.post("/api/challenges", headers=HDR, json={"node_id": nid})
        assert r.status_code == 200, r.text
        j = r.json()
        assert j["source"] == "scripted" and j["label"] == "Scripted"
        assert j["question"] and j["node_id"] == nid and j["note"]
        assert "flag_off" not in str(j)
        lst = (await c.get(f"/api/challenges?node_id={nid}")).json()["items"]
        assert [x["id"] for x in lst] == [j["id"]]


async def test_ai_challenge_when_flag_on_and_consented(env):  # noqa: F811
    adapter = FakeAdapter([AI_Q])
    _enable_ai(env, adapter)
    async with env.session_client() as c:
        assert (await c.get("/api/consent")).json()["ai_available"] is True
        nid = await _node_with_evidence(c)
        # no consent yet: scripted, adapter untouched
        r = await c.post("/api/challenges", headers=HDR, json={"node_id": nid})
        assert r.json()["source"] == "scripted" and adapter.call_count == 0
        await c.post("/api/consent", headers=HDR, json={"decision": "grant"})
        r = await c.post("/api/challenges", headers=HDR, json={"node_id": nid})
        j = r.json()
        assert j["source"] == "ai" and j["label"] == "AI-generated" and j["note"] is None
        assert {x["type"] for x in j["evidence_refs"]} == {"hypothesis", "execution_record"}
        assert adapter.call_count == 1
        await c.post("/api/consent", headers=HDR, json={"decision": "withdraw"})
        r = await c.post("/api/challenges", headers=HDR, json={"node_id": nid})
        assert r.json()["source"] == "scripted" and adapter.call_count == 1


async def test_decline_keeps_other_features_working(env):  # noqa: F811
    async with env.session_client() as c:
        await c.post("/api/consent", headers=HDR, json={"decision": "decline"})
        assert (await c.post("/api/hypotheses", headers=HDR, json=HYP)).status_code == 200
        assert (await _run_query(c))
        assert (await c.post("/api/hints", headers=HDR,
                             json={"phase": "investigation", "stage": "brief"})).status_code == 200
        assert (await c.get("/api/reasoning-graph")).status_code == 200
        lv = (await c.get("/api/assistance-levels")).json()
        assert lv["investigation"]["level"] == "Light"  # only the one hint requested counts
        nid = (await c.get("/api/reasoning-graph")).json()["nodes"][0]["id"]
        assert (await c.post("/api/challenges", headers=HDR, json={"node_id": nid})).status_code == 200
        # challenges are not hints
        lv2 = (await c.get("/api/assistance-levels")).json()
        assert len(lv2["investigation"]["hints"]) == 1


async def test_cross_session_node_is_identical_404(env):  # noqa: F811
    async with env.session_client() as a, env.session_client() as b:
        nid = await _node_with_evidence(a)
        r1 = await b.post("/api/challenges", headers=HDR, json={"node_id": nid})
        r2 = await b.post("/api/challenges", headers=HDR, json={"node_id": str(uuid.uuid4())})
        r3 = await b.post("/api/challenges", headers=HDR, json={"node_id": "not-a-uuid"})
        for r in (r1, r2, r3):
            assert r.status_code == 404 and r.json() == r1.json()
        assert (await b.get(f"/api/challenges?node_id={nid}")).json() == {"items": []}


async def test_challenges_get_has_no_session_and_post_requires_csrf(env):  # noqa: F811
    async with env.client() as c:
        assert (await c.get("/api/challenges")).json() == {"items": []}
    assert env.session_count() == 0
    async with env.session_client() as c:
        bad = {k: v for k, v in HDR.items() if k != "X-Tobstack-CSRF"}
        assert (await c.post("/api/consent", headers=bad, json={"decision": "grant"})).status_code == 403


def test_forbidden_figures_accessor_is_empty_when_not_loaded():
    reveal.clear_figures()
    assert reveal.forbidden_figures() == frozenset()
    reveal.load_figures(reveal.RevealedFigures(1000, 25))
    try:
        assert reveal.forbidden_figures() == frozenset({1000, 25})
    finally:
        reveal.clear_figures()

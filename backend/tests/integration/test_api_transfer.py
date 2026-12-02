"""API integration tests for the transfer endpoints (task 17.3).

**Validates: Requirements 11.1, 11.2, 11.4, 11.7, 11.8, 11.10, 11.13**
"""
from __future__ import annotations

import uuid

import pytest
from app.api.transfer import QUESTION, REQUIRED_FIELDS
from app.case.check import verify_and_cache
from app.case.reveal import (clear_figures, clear_segment_reference,
                             segment_reference_for_comparison)
from tests.integration.test_api_reasoning import HDR, env  # noqa: F401
from tests.integration.test_transfer_service_smoke import ANSWER_SQL

REQ_11_2 = ("Calculate net revenue for each customer segment: the gross sales from eligible "
            "orders minus completed refunds associated with those orders, attributed to the "
            "customer's segment.")
WRONG_SQL = ANSWER_SQL.replace("COALESCE(r.v, 0))::bigint", "COALESCE(r.v, 0) + "
                               "CASE WHEN g.s = 'Business' THEN 1 ELSE 0 END)::bigint")


@pytest.fixture(autouse=True)
def reference(env):  # noqa: F811
    verify_and_cache(env.db.url("lab_reference_ro"))
    yield
    clear_figures()
    clear_segment_reference()


def _session_id(env_) -> uuid.UUID:  # noqa: F811
    with env_.db.admin() as conn:
        rows = conn.execute("SELECT id FROM app.sessions").fetchall()
    assert len(rows) == 1
    return rows[0][0]


def _insert_report(env_, outcome: str) -> None:  # noqa: F811
    sid = _session_id(env_)
    fm = cm = outcome == "matched"
    with env_.db.admin() as conn:
        conn.execute(
            "INSERT INTO app.report_submissions (id, session_id, outcome, figure_matches, "
            "cause_matches) VALUES (%s, %s, %s, %s, %s)", (uuid.uuid4(), sid, outcome, fm, cm))


def _numbers(obj):
    if isinstance(obj, bool):
        return
    if isinstance(obj, int):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _numbers(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _numbers(v)


def _assert_no_reference_values(payload) -> None:
    """Outside the learner's own execution record, no reference value appears."""
    ref = set(segment_reference_for_comparison().values())
    if isinstance(payload, dict):
        payload = {k: v for k, v in payload.items() if k != "execution"}
    assert not ref & set(_numbers(payload))


async def test_gets_create_no_session_and_serve_question(env):  # noqa: F811
    async with env.client() as c:
        s = await c.get("/api/transfer/status")
        a = await c.get("/api/transfer/attempts")
    assert s.status_code == a.status_code == 200
    j = s.json()
    assert j["question"] == QUESTION == REQ_11_2
    assert j["required_fields"] == REQUIRED_FIELDS == ["Customer_Segment",
                                                        "Net_Revenue_Minor_Units"]
    assert j["unlocked"] is False and j["started"] is False and j["attempt_count"] == 0
    assert a.json() == {"attempt_count": 0, "items": []}
    assert env.session_count() == 0


async def test_locked_start_and_answer_before_start_are_409(env):  # noqa: F811
    async with env.session_client() as c:
        r = await c.post("/api/transfer/start", headers=HDR, json={})
        assert r.status_code == 409 and "locked" in r.json()["detail"]
        _insert_report(env, "figure_mismatch")
        r = await c.post("/api/transfer/start", headers=HDR, json={})
        assert r.status_code == 409
        st = (await c.get("/api/transfer/status")).json()
        assert st["unlocked"] is False and st["locked_message"]

        _insert_report(env, "matched")
        assert (await c.get("/api/transfer/status")).json()["unlocked"] is True
        r = await c.post("/api/transfer/answer", headers=HDR, json={"sql": ANSWER_SQL})
        assert r.status_code == 409 and "Start" in r.json()["detail"]
    with env.db.admin() as conn:
        assert conn.execute("SELECT count(*) FROM app.execution_records").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM app.transfer_starts").fetchone()[0] == 0


async def test_start_is_idempotent_and_sets_transfer_level(env):  # noqa: F811
    async with env.session_client() as c:
        lv = (await c.get("/api/assistance-levels")).json()
        assert lv["transfer"]["level"] == "Not_Attempted"
        _insert_report(env, "matched")
        a = await c.post("/api/transfer/start", headers=HDR, json={})
        b = await c.post("/api/transfer/start", headers=HDR, json={})
        assert a.status_code == b.status_code == 200
        assert a.json()["newly_started"] is True and b.json()["newly_started"] is False
        assert a.json()["started_at"] == b.json()["started_at"]
        st = (await c.get("/api/transfer/status")).json()
        assert st["started"] is True and st["unlocked"] is True
        lv = (await c.get("/api/assistance-levels")).json()
        assert lv["transfer"]["level"] == "Unaided"


async def test_answer_outcomes_attempts_and_no_correct_values(env):  # noqa: F811
    async with env.session_client() as c:
        _insert_report(env, "matched")
        assert (await c.post("/api/transfer/start", headers=HDR, json={})).status_code == 200

        r = await c.post("/api/transfer/answer", headers=HDR, json={"sql": WRONG_SQL})
        assert r.status_code == 200, r.text
        j = r.json()
        assert j["outcome"] == "value_mismatch" and j["differing_segments"] == ["Business"]
        assert j["structural_issues"] == [] and j["attempt_count"] == 1
        assert j["execution"]["context"] == "transfer" and j["execution"]["rows"]
        assert j["execution"]["audit"]["outcome"]
        _assert_no_reference_values(j)
        # the correct value of the differing segment appears nowhere, not even in the rows
        assert segment_reference_for_comparison()["Business"] not in set(_numbers(j))

        r = await c.post("/api/transfer/answer", headers=HDR, json={
            "sql": "SELECT customer_segment, 1 FROM case_data.customers "
                   "WHERE customer_segment <> 'Business' GROUP BY customer_segment"})
        j = r.json()
        assert j["outcome"] == "structural_mismatch" and j["attempt_count"] == 2
        assert any("Business" in m and "missing" in m for m in j["structural_issues"])
        assert j["differing_segments"] == []

        j = (await c.post("/api/transfer/answer", headers=HDR,
                          json={"sql": "SELECT 1, 2, 3"})).json()
        assert j["outcome"] == "structural_mismatch"
        assert any("exactly two fields" in m for m in j["structural_issues"])

        j = (await c.post("/api/transfer/answer", headers=HDR,
                          json={"sql": "DELETE FROM case_data.orders"})).json()
        assert j["outcome"] == "rejected" and j["execution"]["outcome"] == "rejected"

        j = (await c.post("/api/transfer/answer", headers=HDR, json={"sql": ANSWER_SQL})).json()
        assert j["outcome"] == "matched" and j["attempt_count"] == 5
        assert j["differing_segments"] == [] and j["structural_issues"] == []

        lst = (await c.get("/api/transfer/attempts")).json()
        assert lst["attempt_count"] == 5
        assert [x["outcome"] for x in lst["items"]] == [
            "value_mismatch", "structural_mismatch", "structural_mismatch", "rejected", "matched"]
        assert lst["items"][0]["differing_segments"] == ["Business"]
        assert any("missing" in m for m in lst["items"][1]["structural_issues"])
        _assert_no_reference_values(lst)
        st = (await c.get("/api/transfer/status")).json()
        assert st["attempt_count"] == 5
        _assert_no_reference_values(st)


async def test_other_session_cannot_see_attempts(env):  # noqa: F811
    async with env.session_client() as c:
        _insert_report(env, "matched")
        await c.post("/api/transfer/start", headers=HDR, json={})
        await c.post("/api/transfer/answer", headers=HDR, json={"sql": ANSWER_SQL})
    async with env.session_client() as other:
        lst = (await other.get("/api/transfer/attempts")).json()
        st = (await other.get("/api/transfer/status")).json()
    assert lst == {"attempt_count": 0, "items": []}
    assert st["unlocked"] is False and st["started"] is False

"""Cross-cutting API contract tests (task 19.4).

Route inventory and read-only GETs, non-disclosure of the Reconciliation and Discrepancy before
a matched report, Transfer locked until matched, and one full learner journey through the API.

**Validates: Requirements 1.3, 10.7, 11.1, 13.1, 14.9**
"""
from __future__ import annotations

import re
import uuid

import pytest
from app.case.check import verify_and_cache
from app.case.reveal import (
    MatchedReportProof,
    clear_figures,
    clear_segment_reference,
    forbidden_figures,
    reconciliation_for_comparison,
    reveal_figures,
)
from app.report.models import DISTRACTOR_IDS, ROOT_CAUSE_ID
from tests.integration.test_api_reasoning import HDR, HYP, env  # noqa: F401
from tests.integration.test_transfer_service_smoke import ANSWER_SQL

# Every /api route, classified. A new route fails test_route_inventory until added here.
EXPECTED_ROUTES: dict[str, set[str]] = {
    "/api/assistance-levels": {"get"},
    "/api/case/brief": {"get"},
    "/api/case/schema": {"get"},
    "/api/challenges": {"get", "post"},
    "/api/consent": {"get", "post"},
    "/api/hints": {"post"},
    "/api/hypotheses": {"post"},
    "/api/hypotheses/{node_id}/branch": {"post"},
    "/api/hypotheses/{node_id}/evidence": {"post"},
    "/api/hypotheses/{node_id}/revise": {"post"},
    "/api/hypotheses/{node_id}/status": {"post"},
    "/api/queries": {"get", "post"},
    "/api/queries/{record_id}": {"get"},
    "/api/reasoning-graph": {"get"},
    "/api/report": {"post"},
    "/api/report/candidates": {"get"},
    "/api/report/latest": {"get"},
    "/api/report/latest/export": {"get"},
    "/api/session/bootstrap": {"post"},
    "/api/summary": {"get"},
    "/api/transfer/answer": {"post"},
    "/api/transfer/attempts": {"get"},
    "/api/transfer/start": {"post"},
    "/api/transfer/status": {"get"},
}


@pytest.fixture(autouse=True)
def reference(env):  # noqa: F811
    verify_and_cache(env.db.url("lab_reference_ro"))
    yield
    clear_figures()
    clear_segment_reference()


def _snapshot(env_) -> dict:
    """Row counts of every app table plus the one mutable column."""
    snap: dict = {}
    with env_.db.admin() as conn:
        tables = [r[0] for r in conn.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'app' AND table_type = 'BASE TABLE' ORDER BY 1")]
        for t in tables:
            snap[t] = conn.execute(f'SELECT count(*) FROM app."{t}"').fetchone()[0]
        snap["last_active"] = conn.execute(
            "SELECT array_agg(last_active_at ORDER BY id) FROM app.sessions").fetchone()[0]
    return snap


def _figure_patterns() -> list[re.Pattern]:
    """Regexes for the Reconciliation and Discrepancy in cents and dollar forms."""
    proof = MatchedReportProof.from_matched_report(
        session_id=uuid.uuid4(), report_submission_id=uuid.uuid4(), outcome="matched")
    fig = reveal_figures(proof)
    values = {fig.reconciliation_minor_units, fig.discrepancy_minor_units}
    assert values == set(forbidden_figures())
    forms: set[str] = set()
    for cents in values:
        dollars, rem = divmod(abs(cents), 100)
        forms |= {str(cents), f"{dollars}.{rem:02d}", f"{dollars:,}.{rem:02d}",
                  f"${dollars}.{rem:02d}", f"${dollars:,}.{rem:02d}"}
        if rem == 0:
            forms |= {str(dollars), f"{dollars:,}", f"${dollars:,}"}
    return [re.compile(rf"(?<![\w.,]){re.escape(f)}(?![\w]|[.,]\d)") for f in forms]


_ECHO = re.compile(r'"corrected_figure_minor_units":-?\d+|Corrected figure[^\n]*', re.IGNORECASE)


def _hits(text: str, patterns) -> list[str]:
    # The learner's own submitted figure is echoed back by report responses and the export;
    # that is not a disclosure, so it is removed before scanning.
    text = _ECHO.sub("", text)
    return [p.pattern for p in patterns if p.search(text)]


class Recorder:
    """Wraps a client and keeps (kind, method, path, body_text) for every response."""

    def __init__(self, client):
        self.c, self.log = client, []

    async def get(self, path, **kw):
        r = await self.c.get(path, **kw)
        self.log.append((path, "GET", r.text))
        return r

    async def post(self, path, json=None, **kw):
        r = await self.c.post(path, headers=HDR, json={} if json is None else json, **kw)
        self.log.append((path, "POST", r.text))
        return r


def _is_report_path(path: str) -> bool:
    return path.startswith("/api/report") and path != "/api/report/candidates"


# ---------------------------------------------------------------- 1) route inventory

def test_route_inventory(env):  # noqa: F811
    paths = {p: set(m) for p, m in env.app.openapi()["paths"].items() if p.startswith("/api")}
    assert paths == EXPECTED_ROUTES
    for p, methods in paths.items():
        assert methods <= {"get", "post"}, f"{p} uses {methods - {'get', 'post'}}"


async def test_get_routes_change_nothing_and_set_no_cookie(env):  # noqa: F811
    gets = [p for p, m in EXPECTED_ROUTES.items() if "get" in m]
    uid = str(uuid.uuid4())

    def url(p: str) -> str:
        return p.replace("{record_id}", uid).replace("{node_id}", uid)

    # without a session
    before = _snapshot(env)
    async with env.client() as c:
        for p in gets:
            r = await c.get(url(p))
            assert r.status_code < 500, (p, r.text)
            assert "set-cookie" not in r.headers, p
    assert _snapshot(env) == before and env.session_count() == 0

    # with a session that has some data
    async with env.session_client() as c:
        await c.post("/api/hypotheses", headers=HDR, json=HYP)
        await c.post("/api/queries", headers=HDR,
                     json={"sql_text": "SELECT count(*) FROM case_data.orders"})
        before = _snapshot(env)
        for p in gets:
            r = await c.get(url(p))
            assert r.status_code < 500, (p, r.text)
            assert "set-cookie" not in r.headers, p
        assert _snapshot(env) == before


# ---------------------------------------------------------------- journey helpers

def _report_body(rec: str, cause: str, figure: int) -> dict:
    return {"selected_cause": cause, "explanation": "Refund rows multiply the order totals.",
            "supporting_execution_ids": [rec], "corrected_figure_minor_units": figure,
            "distractor_evidence": {d: {"execution_id": rec, "note": "ruled out"}
                                    for d in DISTRACTOR_IDS}}


async def _investigate(c: Recorder) -> dict:
    """bootstrap-to-second-hypothesis, challenge and hint. Returns ids used later."""
    assert (await c.c.post("/api/session/bootstrap", headers=HDR)).status_code == 200
    assert (await c.get("/api/case/brief")).status_code == 200
    schema = await c.get("/api/case/schema")
    assert schema.status_code == 200 and "order_items" in schema.text

    h1 = (await c.post("/api/hypotheses", HYP)).json()
    q = await c.post("/api/queries", {"sql_text": "SELECT count(*) FROM case_data.orders"})
    assert q.status_code == 200 and q.json()["outcome"] == "success", q.text
    rec = q.json()["id"]
    link = (await c.post(f"/api/hypotheses/{h1['id']}/evidence",
                         {"execution_record_ids": [rec], "note": "baseline count"})).json()["links"][0]
    r = await c.post(f"/api/hypotheses/{h1['id']}/status",
                     {"status": "Falsified", "evidence_link_ids": [link["id"]],
                      "interpretation": "Order counts are consistent."})
    assert r.status_code == 200 and r.json()["status"] == "Falsified", r.text
    r = await c.post(f"/api/hypotheses/{h1['id']}/branch",
                     {"claim": "Joins duplicate rows", "rationale": "Try joins", "confidence": "Low"})
    assert r.status_code == 200, r.text
    h2 = (await c.post("/api/hypotheses", HYP)).json()

    ch = await c.post("/api/challenges", {"node_id": h1["id"]})
    assert ch.status_code == 200 and ch.json()["source"] == "scripted", ch.text
    hint = await c.post("/api/hints", {"phase": "investigation", "stage": "brief"})
    assert hint.status_code == 200, hint.text
    return {"rec": rec, "h1": h1["id"], "h2": h2["id"]}


# ---------------------------------------------------------------- 2) + 3) + 4)

async def test_journey_figures_gating_transfer_and_summary(env):  # noqa: F811
    patterns = _figure_patterns()
    recon = reconciliation_for_comparison()
    assert recon is not None

    async with env.session_client() as raw:
        c = Recorder(raw)
        c.c = raw
        ids = await _investigate(c)

        # transfer locked before any matched report
        st = (await c.get("/api/transfer/status")).json()
        assert st["unlocked"] is False and st["started"] is False
        for path, body in (("/api/transfer/start", {}),
                           ("/api/transfer/answer", {"sql": ANSWER_SQL})):
            r = await c.post(path, body)
            assert r.status_code == 409, (path, r.text)

        # report mismatches (candidates list never names the right cause)
        cands = await c.get("/api/report/candidates")
        assert ROOT_CAUSE_ID in cands.text
        wrong_cause = next(x["id"] for x in cands.json()["causes"] if x["id"] != ROOT_CAUSE_ID)
        assert (await c.post("/api/report", _report_body(ids["rec"], ROOT_CAUSE_ID, 1))
                ).json()["outcome"] == "figure_mismatch"
        assert (await c.post("/api/report", _report_body(ids["rec"], wrong_cause, recon))
                ).json()["outcome"] == "cause_mismatch"
        assert (await c.post("/api/report", _report_body(ids["rec"], wrong_cause, 2))
                ).json()["outcome"] == "both_mismatch"
        (await c.get("/api/report/latest"))
        (await c.get("/api/report/latest/export"))
        for p in ("/api/summary", "/api/assistance-levels", "/api/reasoning-graph",
                  "/api/queries", "/api/transfer/status", "/api/transfer/attempts"):
            await c.get(p)

        # still locked after mismatches
        r = await c.post("/api/transfer/start", {})
        assert r.status_code == 409

        # nothing so far discloses the figures
        for path, method, text in c.log:
            assert not _hits(text, patterns), (method, path, _hits(text, patterns))

        # matched report
        r = await c.post("/api/report", _report_body(ids["rec"], ROOT_CAUSE_ID, recon))
        j = r.json()
        assert r.status_code == 200 and j["outcome"] == "matched", r.text
        assert j["revealed"]["reconciliation_minor_units"] == recon
        assert j["assistance"]["transfer_level"] == "Not_Attempted"
        export = await c.get("/api/report/latest/export")
        assert f"{recon}" in export.text

        # transfer unlocks, then runs
        assert (await c.get("/api/transfer/status")).json()["unlocked"] is True
        s = await c.post("/api/transfer/start", {})
        assert s.status_code == 200 and s.json()["newly_started"] is True
        a = await c.post("/api/transfer/answer", {"sql": ANSWER_SQL})
        assert a.status_code == 200 and a.json()["outcome"] == "matched", a.text
        summary = (await c.get("/api/summary")).json()
        for p in ("/api/transfer/attempts", "/api/transfer/status", "/api/queries",
                  "/api/assistance-levels", "/api/reasoning-graph"):
            await c.get(p)

        # summary
        assert summary["hypothesis_count"] == 3 and summary["falsified_count"] == 1
        assert summary["report_outcome"] == "matched"
        assert summary["investigation"]["level"] == "Light"
        assert len(summary["investigation"]["hints"]) == 1
        assert summary["transfer"]["level"] == "Unaided"
        assert summary["transfer"]["outcome"] == "matched"
        assert summary["transfer"]["attempt_count"] == 1
        assert "Not attempted" not in summary["transfer"]["level_label"]

    # after the match, the figures appear only in report responses and the export
    shown_in_report = False
    after_match = False
    for path, method, text in c.log:
        if method == "POST" and path == "/api/report" and '"outcome":"matched"' in text:
            after_match = True
        if not after_match:
            continue
        if _is_report_path(path):
            shown_in_report = shown_in_report or bool(_hits(text, patterns))
        else:
            assert not _hits(text, patterns), (method, path, _hits(text, patterns))
    assert shown_in_report

"""Report Service (Requirements 10.1 to 10.11, 13.5).

submit_report: completeness -> evaluate (pure) -> ONE transaction that appends the
report_submissions row (carrying its outcome) and its evidence/hypothesis rows. Nothing is
updated afterwards. Rejected (incomplete) submissions are recorded too (10.10).

The Reconciliation is read through `reconciliation_for_comparison()` (internal, comparison
only). It never appears in a response unless the stored row is `matched`, in which case the
figures come from `reveal_figures(MatchedReportProof)` built from that stored row (10.7).
"""
from __future__ import annotations

from uuid import UUID

from app.assistance.levels import AssistanceLevel
from app.assistance.service import AssistanceService
from app.case.reveal import (
    FiguresNotLoadedError, MatchedReportProof, reconciliation_for_comparison, reveal_figures,
)
from app.execution.repository import StoredExecutionRecord, get_execution_record
from app.reasoning.models import HYPOTHESIS_NODE_TYPES, derive_current_status
from app.reasoning.repository import ReasoningRepository
from app.report.evaluate import completeness, evaluate_report
from app.report.models import (
    AssistanceSummary, MissingItem, ReportEvidenceView, ReportHypothesisView, ReportResult,
    ReportSubmission, Revealed, StoredReport,
)
from app.report.repository import ReportRepository
from app.sessions.repository_base import NotFoundError

EXCERPT_ROWS = 10

MESSAGES = {
    "rejected_incomplete": "Your report is incomplete. Add the missing items and submit again.",
    "figure_mismatch": "Your cause matches, but your corrected figure does not. Recheck the "
                       "figure and submit again.",
    "cause_mismatch": "Your corrected figure matches, but your selected cause does not. "
                      "Revisit the evidence and submit again.",
    "both_mismatch": "Neither your corrected figure nor your selected cause matches. Keep "
                     "investigating and submit again.",
    "matched": "Your corrected figure and cause both match.",
}


def _level(level) -> str:
    return level.value if isinstance(level, AssistanceLevel) else str(level)


class ReportService:
    def __init__(self, app_pool, assistance: AssistanceService | None = None) -> None:
        self._pool = app_pool
        self._assistance = assistance or AssistanceService(app_pool)

    async def submit_report(self, session_id: UUID, sub: ReportSubmission) -> ReportResult:
        reconciliation = reconciliation_for_comparison()
        if reconciliation is None:
            raise FiguresNotLoadedError("case figures have not been computed")
        async with self._pool.connection() as conn, conn.transaction():
            rrepo = ReasoningRepository(conn, session_id)
            nodes, edges = await rrepo.list_nodes(), await rrepo.list_edges()
            hyps = [n for n in nodes if n.node_type in HYPOTHESIS_NODE_TYPES]

            # Every cited record must be owned by this session (identical 404 otherwise).
            refs = list(sub.supporting_evidence) + list(sub.distractor_evidence.values())
            for ev in refs:
                if ev.execution_record_id is not None and await get_execution_record(
                        conn, session_id, ev.execution_record_id) is None:
                    raise NotFoundError

            missing = completeness(
                hypothesis_count=len(hyps), selected_cause=sub.selected_cause,
                explanation=sub.explanation, corrected_figure=sub.corrected_figure_minor_units,
                supporting_record_ids=[e.execution_record_id for e in sub.supporting_evidence],
                distractor_evidence=sub.distractor_evidence)
            if missing:
                ev = evaluate_report(None, None, reconciliation)
            else:
                ev = evaluate_report(sub.corrected_figure_minor_units, sub.selected_cause,
                                     reconciliation)

            repo = ReportRepository(conn, session_id)
            figure = sub.corrected_figure_minor_units
            if isinstance(figure, bool) or not isinstance(figure, int):
                figure = None
            stored = await repo.insert_submission(
                outcome=ev.outcome, selected_cause=sub.selected_cause,
                explanation=sub.explanation, figure=figure,
                missing_items=[{"code": m.code, "label": m.label} for m in missing]
                if missing else None,
                figure_matches=ev.figure_matches, cause_matches=ev.cause_matches)
            for e in sub.supporting_evidence:
                if e.execution_record_id is not None:
                    await repo.insert_evidence(stored.id, e.execution_record_id, "supporting",
                                               None, (e.note or "").strip())
            for d, e in sub.distractor_evidence.items():
                if e.execution_record_id is not None and d in _DISTRACTORS:
                    await repo.insert_evidence(stored.id, e.execution_record_id, "distractor",
                                               d, (e.note or "").strip())
            for n in hyps:
                await repo.insert_hypothesis_snapshot(
                    stored.id, n.id, derive_current_status(n.id, nodes, edges) or "Open")
        return await self.get_report(session_id, stored.id)

    async def get_report(self, session_id: UUID, report_id: UUID | None = None) -> ReportResult:
        """Build the response from the STORED row; reveal only if that row is matched."""
        async with self._pool.connection() as conn:
            repo = ReportRepository(conn, session_id)
            stored = await (repo.get(report_id) if report_id else repo.latest())
            stored = repo.require(stored)
            ev_rows = await repo.list_evidence(stored.id)
            hyp_rows = await repo.list_hypothesis_snapshot(stored.id)
            evidence = []
            for r in ev_rows:
                rec = await get_execution_record(conn, session_id, r["execution_record_id"])
                evidence.append(_evidence_view(r, rec))
        levels = await self._assistance.get_levels(session_id)
        revealed = None
        if stored.outcome == "matched":
            proof = MatchedReportProof.from_matched_report(
                session_id=session_id, report_submission_id=stored.id, outcome=stored.outcome)
            f = reveal_figures(proof)
            revealed = Revealed(f.reconciliation_minor_units, f.discrepancy_minor_units)
        return ReportResult(
            report=stored, message=MESSAGES[stored.outcome],
            missing_items=[MissingItem(m["code"], m["label"]) for m in stored.missing_items or []],
            hypotheses=[ReportHypothesisView(h["reasoning_node_id"], h["claim"], h["rationale"],
                                             h["confidence"], h["final_status"])
                        for h in hyp_rows],
            evidence=evidence,
            assistance=AssistanceSummary(
                investigation_level=_level(levels.investigation),
                investigation_hints=[_hint(r) for r in levels.investigation_records],
                transfer_level=_level(levels.transfer),   # Not_Attempted until transfer begins
                transfer_hints=[_hint(r) for r in levels.transfer_records]),
            revealed=revealed)


_DISTRACTORS = frozenset(
    ("non_eligible_order_status", "non_eligible_refund_status", "null_discount",
     "refund_free_orders", "single_item_multi_refund"))


def _hint(r) -> dict:
    return {"hint_id": r.hint_id, "stage": r.stage, "tier": r.tier}


def _evidence_view(r: dict, rec: StoredExecutionRecord | None) -> ReportEvidenceView:
    return ReportEvidenceView(
        role=r["role"], distractor_id=r["distractor_id"],
        execution_record_id=r["execution_record_id"], note=r["note"],
        query_text=rec.query_text if rec else "",
        columns=rec.columns if rec else None,
        result_excerpt=(rec.rows or [])[:EXCERPT_ROWS] if rec and rec.rows is not None else None,
        audit_outcome=rec.audit_outcome if rec else "",
        audit_findings=list(rec.audit_findings) if rec else [])

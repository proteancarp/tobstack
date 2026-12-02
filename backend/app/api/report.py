"""Root_Cause_Report endpoints (Requirements 10.1, 10.2, 10.4 to 10.7, 10.11).

Status convention: a syntactically valid submission always returns 200 with the stored
result, whatever its outcome (rejected_incomplete, figure_mismatch, cause_mismatch,
both_mismatch, matched). Incomplete and mismatched submissions are recorded (10.10) and are
not HTTP errors; the body names missing items and the separate figure/cause results.
Malformed bodies (non-integer figure, unknown distractor id, bad UUID shape in a field typed
as UUID text is treated as not found) return 422/404 and record nothing. A cited execution id
that is not owned by the session, or does not exist, gives the identical 404 and records nothing.

The Reconciliation and Discrepancy appear only when the stored row is `matched`.
GET endpoints never create a session.
"""
from __future__ import annotations

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, ConfigDict, StrictInt, field_validator

from app.case.reveal import FiguresNotLoadedError
from app.report.export import render_text
from app.report.models import (CAUSE_LABELS, CANDIDATE_CAUSES, DISTRACTOR_IDS, EvidenceRef,
                               ReportResult, ReportSubmission)
from app.report.service import ReportService
from app.sessions.deps import current_session, existing_session
from app.sessions.repository_base import NOT_FOUND_BODY, NOT_FOUND_STATUS, NotFoundError
from app.sessions.service import SessionContext

router = APIRouter(prefix="/api", tags=["report"])


class DistractorEvidenceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    execution_id: str | None = None
    note: str | None = None


class ReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    selected_cause: str | None = None
    explanation: str | None = None
    supporting_execution_ids: list[str] = []
    corrected_figure_minor_units: StrictInt | None = None
    distractor_evidence: dict[str, DistractorEvidenceIn] = {}

    @field_validator("distractor_evidence")
    @classmethod
    def _known_distractors(cls, v):
        unknown = [k for k in v if k not in DISTRACTOR_IDS]
        if unknown:
            raise ValueError(f"Unknown distractor id: {unknown[0]}")
        return v


class CandidateOut(BaseModel):
    id: str
    label: str


class CandidatesOut(BaseModel):
    causes: list[CandidateOut]
    distractor_ids: list[str]


class MissingItemOut(BaseModel):
    code: str
    label: str


class EvidenceOut(BaseModel):
    role: str
    distractor_id: str | None
    execution_record_id: str
    note: str
    query_text: str
    columns: list[str] | None
    result_excerpt: list | None
    audit_outcome: str
    audit_findings: list[dict]


class HypothesisOut(BaseModel):
    reasoning_node_id: str
    claim: str | None
    rationale: str | None
    confidence: str | None
    final_status: str


class HintRefOut(BaseModel):
    hint_id: str
    stage: str
    tier: int


class AssistanceOut(BaseModel):
    investigation_level: str
    investigation_hints: list[HintRefOut]
    transfer_level: str
    transfer_hints: list[HintRefOut]


class RevealedOut(BaseModel):
    reconciliation_minor_units: int
    discrepancy_minor_units: int


class ReportOut(BaseModel):
    id: str
    submitted_at: datetime
    outcome: str
    message: str
    selected_cause: str | None
    selected_cause_label: str | None
    explanation: str | None
    corrected_figure_minor_units: int | None
    figure_matches: bool | None
    cause_matches: bool | None
    missing_items: list[MissingItemOut]
    hypotheses: list[HypothesisOut]
    evidence: list[EvidenceOut]
    assistance: AssistanceOut
    revealed: RevealedOut | None


def _out(r: ReportResult) -> ReportOut:
    s, a = r.report, r.assistance
    return ReportOut(
        id=str(s.id), submitted_at=s.submitted_at, outcome=s.outcome, message=r.message,
        selected_cause=s.selected_cause, selected_cause_label=CAUSE_LABELS.get(s.selected_cause or ""),
        explanation=s.explanation, corrected_figure_minor_units=s.corrected_figure_minor_units,
        figure_matches=s.figure_matches, cause_matches=s.cause_matches,
        missing_items=[MissingItemOut(code=m.code, label=m.label) for m in r.missing_items],
        hypotheses=[HypothesisOut(reasoning_node_id=str(h.reasoning_node_id), claim=h.claim,
                                  rationale=h.rationale, confidence=h.confidence,
                                  final_status=h.final_status) for h in r.hypotheses],
        evidence=[EvidenceOut(role=e.role, distractor_id=e.distractor_id,
                              execution_record_id=str(e.execution_record_id), note=e.note,
                              query_text=e.query_text, columns=e.columns,
                              result_excerpt=e.result_excerpt, audit_outcome=e.audit_outcome,
                              audit_findings=e.audit_findings) for e in r.evidence],
        assistance=AssistanceOut(
            investigation_level=a.investigation_level,
            investigation_hints=[HintRefOut(**h) for h in a.investigation_hints],
            transfer_level=a.transfer_level,
            transfer_hints=[HintRefOut(**h) for h in a.transfer_hints]),
        revealed=RevealedOut(reconciliation_minor_units=r.revealed.reconciliation_minor_units,
                             discrepancy_minor_units=r.revealed.discrepancy_minor_units)
        if r.revealed else None)


def _uuid(value: str) -> UUID:
    try:
        return UUID(value)
    except (ValueError, AttributeError, TypeError):
        raise NotFoundError from None


def _not_found() -> JSONResponse:
    return JSONResponse(NOT_FOUND_BODY, status_code=NOT_FOUND_STATUS)


@router.get("/report/candidates", response_model=CandidatesOut)
async def candidates() -> CandidatesOut:
    """Fixed list in a fixed order; nothing indicates which cause is correct."""
    return CandidatesOut(causes=[CandidateOut(id=i, label=lbl) for i, lbl in CANDIDATE_CAUSES],
                         distractor_ids=list(DISTRACTOR_IDS))


@router.post("/report", response_model=ReportOut)
async def submit_report(body: ReportRequest, request: Request,
                        ctx: SessionContext = Depends(current_session)):
    svc = ReportService(request.app.state.app_pool)
    try:
        sub = ReportSubmission(
            selected_cause=body.selected_cause, explanation=body.explanation,
            corrected_figure_minor_units=body.corrected_figure_minor_units,
            supporting_evidence=[EvidenceRef(_uuid(i), None) for i in body.supporting_execution_ids],
            distractor_evidence={
                d: EvidenceRef(_uuid(e.execution_id) if e.execution_id else None, e.note)
                for d, e in body.distractor_evidence.items()})
        result = await svc.submit_report(ctx.session_id, sub)
    except NotFoundError:
        return _not_found()
    except FiguresNotLoadedError:
        return JSONResponse({"detail": "The case figures are unavailable right now. "
                                       "Your work is saved. Please try again shortly."},
                            status_code=503)
    return _out(result)


async def _latest(request: Request, ctx: SessionContext | None) -> ReportResult | None:
    if ctx is None:
        return None
    try:
        return await ReportService(request.app.state.app_pool).get_report(ctx.session_id)
    except NotFoundError:
        return None


@router.get("/report/latest", response_model=ReportOut)
async def latest_report(request: Request, ctx: SessionContext | None = Depends(existing_session)):
    result = await _latest(request, ctx)
    return _out(result) if result else _not_found()


@router.get("/report/latest/export")
async def export_latest(request: Request, ctx: SessionContext | None = Depends(existing_session)):
    result = await _latest(request, ctx)
    if result is None:
        return _not_found()
    return PlainTextResponse(
        render_text(result),
        headers={"Content-Disposition": 'attachment; filename="root-cause-report.txt"'})

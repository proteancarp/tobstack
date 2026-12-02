"""Completion summary endpoint (Requirements 9.11, 10.12, 11.12, 13.4).

Read-only. No session cookie: empty defaults, and no session is created. The summary never
carries the Reconciliation or the Discrepancy; it exposes only the latest report outcome label.
When the Transfer_Assistance_Level is Not_Attempted, no transfer hint list and no transfer
outcome beyond "not_attempted" are returned.
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from app.assistance.catalogue import HintTier, get_hint
from app.assistance.levels import AssistanceLevel
from app.assistance.service import AssistanceService
from app.reasoning.models import ReasoningGraph
from app.reasoning.service import ReasoningService
from app.report.repository import ReportRepository
from app.sessions.deps import existing_session
from app.sessions.service import SessionContext
from app.transfer.service import TransferService

router = APIRouter(prefix="/api", tags=["summary"])

NOT_ATTEMPTED_TEXT = "Not attempted"
CLAIM_MAX = 120


class TimelineEvent(BaseModel):
    kind: Literal["created", "revised", "branched", "supported", "falsified"]
    at: datetime
    claim: str


class SummaryHint(BaseModel):
    hint_id: str
    tier: int
    stage: str
    phase: str


class PhaseSummary(BaseModel):
    level: str
    level_label: str
    hints: list[SummaryHint]


class TransferSummary(PhaseSummary):
    outcome: Literal["not_attempted", "in_progress", "matched"]
    attempt_count: int | None = None


class SummaryOut(BaseModel):
    timeline: list[TimelineEvent]
    hypothesis_count: int
    falsified_count: int
    revised_count: int
    investigation: PhaseSummary
    transfer: TransferSummary
    report_outcome: str | None


def _short(text: str | None) -> str:
    t = " ".join((text or "").split())
    return t if len(t) <= CLAIM_MAX else t[: CLAIM_MAX - 1].rstrip() + "…"


def build_timeline(graph: ReasoningGraph) -> list[TimelineEvent]:
    by_id = {v.node.id: v.node for v in graph.nodes}
    parent: dict = {}
    for e in graph.edges:
        if e.relationship in ("supported_by", "falsified_by"):
            parent[e.to_node_id] = e.from_node_id
    events: list[TimelineEvent] = []
    for v in graph.nodes:
        n = v.node
        if n.node_type == "hypothesis":
            events.append(TimelineEvent(kind="created", at=n.created_at, claim=_short(n.claim)))
        elif n.node_type == "revision":
            events.append(TimelineEvent(kind="revised", at=n.created_at, claim=_short(n.claim)))
        elif n.node_type == "branch":
            events.append(TimelineEvent(kind="branched", at=n.created_at, claim=_short(n.claim)))
        elif n.node_type == "status_change" and n.status in ("Supported", "Falsified"):
            p = by_id.get(parent.get(n.id))
            events.append(TimelineEvent(kind=n.status.lower(), at=n.created_at,
                                        claim=_short(p.claim if p else "")))
    return events


def _hints(records) -> list[SummaryHint]:
    out = []
    for r in records:
        h = get_hint(r.phase, r.stage, HintTier(r.tier))
        out.append(SummaryHint(hint_id=h.hint_id, tier=int(h.tier), stage=h.stage,
                               phase=h.phase.value))
    return out


def _label(level: str) -> str:
    return NOT_ATTEMPTED_TEXT if level == AssistanceLevel.NOT_ATTEMPTED.value else level


def _empty() -> SummaryOut:
    return SummaryOut(
        timeline=[], hypothesis_count=0, falsified_count=0, revised_count=0,
        investigation=PhaseSummary(level="Unaided", level_label="Unaided", hints=[]),
        transfer=TransferSummary(level="Not_Attempted", level_label=NOT_ATTEMPTED_TEXT,
                                 hints=[], outcome="not_attempted", attempt_count=None),
        report_outcome=None)


@router.get("/summary", response_model=SummaryOut)
async def summary(request: Request, ctx: SessionContext | None = Depends(existing_session)):
    if ctx is None:
        return _empty()
    pool = request.app.state.app_pool
    graph = await ReasoningService(pool).get_graph(ctx.session_id)
    levels = await AssistanceService(pool).get_levels(ctx.session_id)
    timeline = build_timeline(graph)
    falsified_parents = {e.from_node_id for e in graph.edges if e.relationship == "falsified_by"}
    types = [v.node.node_type for v in graph.nodes]
    async with pool.connection() as conn:
        latest = await ReportRepository(conn, ctx.session_id).latest()

    transfer_level = levels.transfer.value
    if levels.transfer == AssistanceLevel.NOT_ATTEMPTED:
        transfer = TransferSummary(level=transfer_level, level_label=NOT_ATTEMPTED_TEXT,
                                   hints=[], outcome="not_attempted", attempt_count=None)
    else:
        attempts = await TransferService(pool, request.app.state.executor).list_attempts(
            ctx.session_id)
        matched = any(a.outcome == "matched" for a in attempts)
        transfer = TransferSummary(
            level=transfer_level, level_label=_label(transfer_level),
            hints=_hints(levels.transfer_records),
            outcome="matched" if matched else "in_progress", attempt_count=len(attempts))
    return SummaryOut(
        timeline=timeline,
        hypothesis_count=sum(1 for t in types if t in ("hypothesis", "branch")),
        falsified_count=len(falsified_parents),
        revised_count=sum(1 for t in types if t == "revision"),
        investigation=PhaseSummary(level=levels.investigation.value,
                                   level_label=_label(levels.investigation.value),
                                   hints=_hints(levels.investigation_records)),
        transfer=transfer,
        report_outcome=latest.outcome if latest else None)

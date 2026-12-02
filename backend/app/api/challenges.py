"""Consent and challenge endpoints (Requirements 8.3, 8.4, 8.5, 8.12, 8.17, 8.18, 12.8).

GET endpoints never create a session. Consent and challenges never touch assistance records,
so declining consent leaves every other feature unchanged (8.18). No AI provider is selected
(8.19): `ai_available` is true only when the flag is on AND an adapter is present.
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from app.case.reveal import forbidden_figures
from app.config import get_settings
from app.consent.service import NOT_GIVEN, ConsentService
from app.prosecutor.adapter import get_adapter
from app.prosecutor.repository import ChallengeRepository, StoredChallenge
from app.prosecutor.service import ChallengeOrchestrator
from app.reasoning.models import ReasoningError
from app.sessions.deps import current_session, existing_session
from app.sessions.repository_base import NOT_FOUND_BODY, NOT_FOUND_STATUS, NotFoundError
from app.sessions.service import SessionContext

router = APIRouter(prefix="/api", tags=["consent", "challenges"])

NOTICE = {
    "what_is_sent": [
        "The hypothesis you pick: its claim, rationale and confidence.",
        "The text of the queries you linked to that hypothesis as evidence.",
        "A short summary of each linked result: column names, row count and at most 10 sample rows.",
        "The rule-based audit findings stored for those queries.",
    ],
    "not_sent": [
        "The full dataset, results beyond 10 rows, or your other query history.",
        "Your session identifier or anything that identifies you.",
    ],
    "recipient": "an external AI provider (not yet selected)",
    "purpose": "To write a question that challenges your reasoning using your own evidence.",
    "statement": "Nothing is sent before you consent. You can withdraw consent at any time, "
                 "and declining changes nothing else in the lab.",
}
SCRIPTED_NOTE = "AI unavailable or not consented — scripted challenge"
FLAG_OFF_NOTE = "Challenges in this lab are scripted."


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["grant", "decline", "withdraw"]


class ChallengeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    node_id: str


class NoticeOut(BaseModel):
    what_is_sent: list[str]
    not_sent: list[str]
    recipient: str
    purpose: str
    statement: str


class ConsentOut(BaseModel):
    state: str
    ai_available: bool
    notice: NoticeOut


class EvidenceRefOut(BaseModel):
    type: str
    id: str
    label: str


class ChallengeOut(BaseModel):
    id: str
    node_id: str
    kind: str
    question: str
    source: str
    label: str
    evidence_refs: list[EvidenceRefOut]
    note: str | None
    created_at: datetime


class ChallengeList(BaseModel):
    items: list[ChallengeOut]


def _settings(request: Request):
    return getattr(request.app.state, "settings", None) or get_settings()


def _adapter(request: Request):
    """Tests inject `app.state.ai_adapter`; otherwise the (provider-less) default."""
    injected = getattr(request.app.state, "ai_adapter", None)
    return injected if injected is not None else get_adapter(_settings(request))


def _ai_available(request: Request) -> bool:
    return bool(_settings(request).ai_prosecutor_enabled) and _adapter(request) is not None


def _consent_out(request: Request, state: str) -> ConsentOut:
    return ConsentOut(state=state, ai_available=_ai_available(request), notice=NoticeOut(**NOTICE))


_REF_LABELS = {"hypothesis": "Your hypothesis", "execution_record": "Query record",
               "audit_finding": "Audit finding on query record"}


def _challenge_out(c: StoredChallenge) -> ChallengeOut:
    refs = [EvidenceRefOut(type=r["type"], id=r["id"], label=_REF_LABELS.get(r["type"], "Record"))
            for r in c.evidence_refs if "type" in r and "id" in r]
    note = None
    if c.source == "scripted":
        note = FLAG_OFF_NOTE if c.fallback_reason == "flag_off" else SCRIPTED_NOTE
    return ChallengeOut(id=str(c.id), node_id=str(c.reasoning_node_id), kind=c.challenge_kind,
                        question=c.text, source=c.source, label=c.label, evidence_refs=refs,
                        note=note, created_at=c.created_at)


@router.get("/consent", response_model=ConsentOut)
async def get_consent(request: Request, ctx: SessionContext | None = Depends(existing_session)):
    """No session cookie: state is not_given, and no session is created."""
    if ctx is None:
        return _consent_out(request, NOT_GIVEN)
    state = await ConsentService(request.app.state.app_pool).current_state(ctx.session_id)
    return _consent_out(request, state.state)


@router.post("/consent", response_model=ConsentOut)
async def post_consent(body: DecisionRequest, request: Request,
                       ctx: SessionContext = Depends(current_session)):
    state = await ConsentService(request.app.state.app_pool).record(ctx.session_id, body.decision)
    return _consent_out(request, state.state)


def _uuid(value: str) -> UUID:
    try:
        return UUID(value)
    except (ValueError, AttributeError, TypeError):
        raise NotFoundError from None


@router.post("/challenges", response_model=ChallengeOut)
async def create_challenge(body: ChallengeRequest, request: Request,
                           ctx: SessionContext = Depends(current_session)):
    pool = request.app.state.app_pool
    orchestrator = ChallengeOrchestrator(
        pool, _settings(request), _adapter(request), forbidden_figures=forbidden_figures())
    try:
        stored = await orchestrator.challenge(ctx.session_id, _uuid(body.node_id))
    except NotFoundError:
        return JSONResponse(NOT_FOUND_BODY, status_code=NOT_FOUND_STATUS)
    except ReasoningError as e:
        return JSONResponse({"detail": str(e)}, status_code=422)
    return _challenge_out(stored)


@router.get("/challenges", response_model=ChallengeList)
async def list_challenges(request: Request, node_id: str | None = None,
                          ctx: SessionContext | None = Depends(existing_session)):
    if ctx is None:
        return ChallengeList(items=[])
    try:
        nid = _uuid(node_id) if node_id else None
    except NotFoundError:
        return ChallengeList(items=[])
    async with request.app.state.app_pool.connection() as conn:
        items = await ChallengeRepository(conn, ctx.session_id).list_for_node(nid)
    return ChallengeList(items=[_challenge_out(c) for c in items])

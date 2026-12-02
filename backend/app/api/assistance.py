"""Hint endpoints (Requirements 9.1, 9.3, 9.4, 9.11, 10.12). Requesting a hint is a POST
because it appends an Assistance_Record; the levels read is a GET with no side effects."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from app.assistance.catalogue import HintTier, Phase, get_hint
from app.assistance.levels import AssistanceLevel
from app.assistance.repository import AssistanceRecord
from app.assistance.service import (AssistanceService, InvalidHintRequest,
                                    TransferNotStarted)
from app.sessions.deps import current_session, existing_session
from app.sessions.service import SessionContext

router = APIRouter(prefix="/api", tags=["assistance"])


class HintRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    phase: Literal["investigation", "transfer"]
    stage: str
    requested_tier: int | None = None


class HintOut(BaseModel):
    hint_id: str
    tier: int
    text: str
    phase: str
    stage: str


class HintResponse(BaseModel):
    hint: HintOut | None = None
    no_more_hints: bool = False
    message: str | None = None


class PhaseAssistanceOut(BaseModel):
    level: str
    hints: list[HintOut]


class LevelsOut(BaseModel):
    investigation: PhaseAssistanceOut
    transfer: PhaseAssistanceOut


def _hint_out(h) -> HintOut:
    return HintOut(hint_id=h.hint_id, tier=int(h.tier), text=h.text, phase=h.phase.value,
                   stage=h.stage)


def _record_out(r: AssistanceRecord) -> HintOut:
    return _hint_out(get_hint(r.phase, r.stage, HintTier(r.tier)))


@router.post("/hints", response_model=HintResponse)
async def request_hint(body: HintRequest, request: Request,
                       ctx: SessionContext = Depends(current_session)):
    svc = AssistanceService(request.app.state.app_pool)
    try:
        result = await svc.request_hint(ctx.session_id, Phase(body.phase), body.stage,
                                        body.requested_tier)
    except TransferNotStarted as e:
        return JSONResponse({"detail": str(e)}, status_code=409)
    except InvalidHintRequest as e:
        return JSONResponse({"detail": str(e)}, status_code=422)
    if result.no_more_hints:
        return HintResponse(no_more_hints=True, message=result.message)
    return HintResponse(hint=_hint_out(result.hint))


@router.get("/assistance-levels", response_model=LevelsOut)
async def assistance_levels(request: Request,
                            ctx: SessionContext | None = Depends(existing_session)):
    """No session cookie: defaults, and no session is created."""
    if ctx is None:
        return LevelsOut(
            investigation=PhaseAssistanceOut(level=AssistanceLevel.UNAIDED.value, hints=[]),
            transfer=PhaseAssistanceOut(level=AssistanceLevel.NOT_ATTEMPTED.value, hints=[]))
    lv = await AssistanceService(request.app.state.app_pool).get_levels(ctx.session_id)
    return LevelsOut(
        investigation=PhaseAssistanceOut(
            level=lv.investigation.value,
            hints=[_record_out(r) for r in lv.investigation_records]),
        transfer=PhaseAssistanceOut(
            level=lv.transfer.value, hints=[_record_out(r) for r in lv.transfer_records]))

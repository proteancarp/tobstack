"""Transfer_Challenge endpoints (Requirements 11.1, 11.2, 11.4, 11.7, 11.8, 11.10, 11.13).

Status codes: start without a matched report -> 409 (locked); answer before start -> 409.
Mismatch responses name differing SEGMENTS only, never the correct values (11.8); the
reference result is never serialised. GET endpoints never create a session.
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from app.api.queries import _detail_from_result
from app.api.schemas import QueryRecordDetail
from app.case.reveal import FiguresNotLoadedError
from app.sessions.deps import current_session, existing_session
from app.sessions.service import SessionContext
from app.transfer.service import TransferLocked, TransferNotStarted, TransferService

router = APIRouter(prefix="/api/transfer", tags=["transfer"])

QUESTION = ("Calculate net revenue for each customer segment: the gross sales from eligible "
            "orders minus completed refunds associated with those orders, attributed to the "
            "customer's segment.")
REQUIRED_FIELDS = ["Customer_Segment", "Net_Revenue_Minor_Units"]
LOCKED_MESSAGE = ("The transfer challenge is locked. Submit a root-cause report whose corrected "
                  "figure and cause both match, then return here.")
NOT_STARTED_MESSAGE = "Start the transfer challenge before submitting an answer."

_OUTCOME_MESSAGES = {
    "matched": "Match. Every segment's net revenue equals the reference result.",
    "value_mismatch": "The structure is right but some segment values differ. "
                      "Recheck the segments listed, then try again.",
    "structural_mismatch": "The result does not have the required shape. See the issues below.",
    "rejected": "The query was rejected before it ran. See the message in the query result.",
    "rate_limited": "Too many submissions. Wait for the retry time shown, then try again.",
    "execution_error": "The query failed. Read the error message, fix the SQL, and try again.",
    "timeout": "The query ran too long and was stopped. Simplify it and try again.",
}


def issue_message(code: str) -> str:
    kind, _, arg = code.partition(":")
    if kind == "missing_segment":
        return f"The segment {arg} is missing. Return exactly one row for each segment."
    if kind == "duplicate_segment":
        return f"The segment {arg} appears more than once. Return exactly one row per segment."
    if kind == "extra_segment":
        return f"The result contains an unexpected segment row ({arg}). Return only Consumer, Business and Wholesale."
    return {
        "wrong_field_count": "The result must have exactly two fields: Customer_Segment and "
                             "Net_Revenue_Minor_Units.",
        "too_many_rows": "The result has more rows than allowed. Return exactly three rows.",
        "invalid_segment_value": "The first field must contain the segment name as text.",
        "non_integer_value": "The second field must be a whole number of cents.",
    }.get(kind, "The result structure is not valid.")


class QuestionOut(BaseModel):
    question: str
    required_fields: list[str]


class StatusOut(QuestionOut):
    unlocked: bool
    started: bool
    attempt_count: int
    locked_message: str | None = None


class StartOut(BaseModel):
    started: bool
    newly_started: bool
    started_at: datetime


class AnswerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sql: str


class AnswerOut(BaseModel):
    outcome: str
    message: str
    structural_issues: list[str]
    differing_segments: list[str]
    attempt_count: int
    execution: QueryRecordDetail


class AttemptOut(BaseModel):
    id: str
    execution_record_id: str
    attempted_at: datetime
    outcome: str
    structural_issues: list[str]
    differing_segments: list[str]


class AttemptsOut(BaseModel):
    attempt_count: int
    items: list[AttemptOut]


def _svc(request: Request) -> TransferService:
    return TransferService(request.app.state.app_pool, request.app.state.executor)


@router.get("/status", response_model=StatusOut)
async def transfer_status(request: Request,
                          ctx: SessionContext | None = Depends(existing_session)):
    unlocked = started = False
    count = 0
    if ctx is not None:
        svc = _svc(request)
        started = await svc.is_started(ctx.session_id)
        unlocked = started or await svc.is_unlocked(ctx.session_id)
        count = await svc.attempt_count(ctx.session_id) if started else 0
    return StatusOut(question=QUESTION, required_fields=REQUIRED_FIELDS, unlocked=unlocked,
                     started=started, attempt_count=count,
                     locked_message=None if unlocked else LOCKED_MESSAGE)


@router.post("/start", response_model=StartOut)
async def transfer_start(request: Request, ctx: SessionContext = Depends(current_session)):
    try:
        st = await _svc(request).start(ctx.session_id)
    except TransferLocked:
        return JSONResponse({"detail": LOCKED_MESSAGE}, status_code=409)
    return StartOut(started=True, newly_started=st.newly_started, started_at=st.started_at)


@router.post("/answer", response_model=AnswerOut)
async def transfer_answer(body: AnswerRequest, request: Request,
                          ctx: SessionContext = Depends(current_session)):
    try:
        res = await _svc(request).submit_answer(ctx.session_id, body.sql)
    except TransferNotStarted:
        return JSONResponse({"detail": NOT_STARTED_MESSAGE}, status_code=409)
    except FiguresNotLoadedError:
        return JSONResponse({"detail": "The case figures are unavailable right now. "
                                       "Your work is saved. Please try again shortly."},
                            status_code=503)
    cls = res.classification
    return AnswerOut(
        outcome=cls.outcome, message=_OUTCOME_MESSAGES[cls.outcome],
        structural_issues=[issue_message(c) for c in cls.structural_issues],
        differing_segments=list(cls.differing_segments), attempt_count=res.attempt_count,
        execution=_detail_from_result(body.sql, res.execution))


@router.get("/attempts", response_model=AttemptsOut)
async def transfer_attempts(request: Request,
                            ctx: SessionContext | None = Depends(existing_session)):
    if ctx is None:
        return AttemptsOut(attempt_count=0, items=[])
    rows = await _svc(request).list_attempts(ctx.session_id)
    items = [AttemptOut(
        id=str(a.id), execution_record_id=str(a.execution_record_id),
        attempted_at=a.attempted_at, outcome=a.outcome,
        structural_issues=[issue_message(c) for c in (a.structural_issue or "").split(",") if c],
        differing_segments=a.differing_segments) for a in rows]
    return AttemptsOut(attempt_count=len(items), items=items)

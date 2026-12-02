from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from app.api.schemas import (AuditFindingOut, AuditOut, QueryHistoryResponse, QueryRecordDetail,
                             QueryRecordSummary, QueryRequest)
from app.audit.core import NO_FINDINGS_NOTICE
from app.execution.executor import ExecutionResult
from app.execution.repository import (StoredExecutionRecord, get_execution_record,
                                      list_execution_records)
from app.sessions.deps import current_session, existing_session
from app.sessions.repository_base import NOT_FOUND_BODY, NOT_FOUND_STATUS
from app.sessions.service import SessionContext

router = APIRouter(prefix="/api/queries", tags=["queries"])

TRUNCATION_MESSAGE = "Showing first 500 rows. Total row count unknown."


def _audit(outcome: str, findings, inconclusive, reason, notice=None) -> AuditOut:
    if outcome == "No_Findings" and notice is None:
        notice = NO_FINDINGS_NOTICE
    return AuditOut(
        outcome=outcome,
        findings=[AuditFindingOut(rule_id=f["rule_id"], matched_part=f["matched_part"],
                                  reason=f["reason"]) for f in findings],
        inconclusive_rules=list(inconclusive), unsupported_reason=reason, notice=notice)


def _summary_fields(rec: StoredExecutionRecord) -> dict:
    return dict(
        id=str(rec.id), context=rec.context, query_text=rec.query_text,
        submitted_at=rec.submitted_at, outcome=rec.outcome, duration_ms=rec.duration_ms,
        row_count=rec.row_count, truncated=rec.truncated, total_row_count=rec.total_row_count,
        total_row_count_known=rec.total_row_count is not None,
        error_message=rec.error_message, retry_after_s=rec.retry_after_s,
        audit=_audit(rec.audit_outcome, rec.audit_findings, rec.audit_inconclusive,
                     rec.audit_unsupported_reason))


def _detail_from_stored(rec: StoredExecutionRecord) -> QueryRecordDetail:
    return QueryRecordDetail(
        **_summary_fields(rec), columns=rec.columns, rows=rec.rows,
        truncation_message=TRUNCATION_MESSAGE if rec.truncated else None)


def _detail_from_result(sql_text: str, res: ExecutionResult) -> QueryRecordDetail:
    a = res.audit
    audit = _audit(
        a.outcome.value,
        [{"rule_id": f.rule_id, "matched_part": f.matched_part, "reason": f.reason}
         for f in a.findings],
        a.inconclusive_rules, a.unsupported_reason, a.notice)
    return QueryRecordDetail(
        id=str(res.record_id), context=res.context, query_text=sql_text,
        submitted_at=res.submitted_at, outcome=res.outcome, duration_ms=res.duration_ms,
        row_count=res.row_count_returned, truncated=res.truncated,
        total_row_count=res.total_row_count,
        total_row_count_known=res.total_row_count is not None,
        error_message=res.error_message, retry_after_s=res.retry_after_s, audit=audit,
        columns=res.columns,
        rows=[list(r) for r in res.rows] if res.rows is not None else None,
        truncation_message=TRUNCATION_MESSAGE if res.truncated else None,
        rejection_category=res.rejection_category)


def _not_found() -> JSONResponse:
    return JSONResponse(NOT_FOUND_BODY, status_code=NOT_FOUND_STATUS)


@router.post("", response_model=QueryRecordDetail)
async def submit_query(body: QueryRequest, request: Request,
                       ctx: SessionContext = Depends(current_session)):
    executor = getattr(request.app.state, "executor", None)
    if executor is None:
        raise HTTPException(503, "The service is temporarily unavailable. Please try again.")
    res = await executor.execute(ctx.session_id, body.sql_text)
    return _detail_from_result(body.sql_text, res)


@router.get("", response_model=QueryHistoryResponse)
async def query_history(request: Request, limit: int = Query(100, ge=1, le=500),
                        offset: int = Query(0, ge=0),
                        ctx: SessionContext | None = Depends(existing_session)):
    """Chronological history. No session cookie means no history: an empty list."""
    if ctx is None:
        return QueryHistoryResponse(items=[])
    async with request.app.state.app_pool.connection() as conn:
        recs = await list_execution_records(conn, ctx.session_id, limit=limit, offset=offset)
    return QueryHistoryResponse(items=[QueryRecordSummary(**_summary_fields(r)) for r in recs])


@router.get("/{record_id}", response_model=QueryRecordDetail)
async def query_detail(record_id: str, request: Request,
                       ctx: SessionContext | None = Depends(existing_session)):
    try:
        rid = UUID(record_id)
    except ValueError:
        return _not_found()
    if ctx is None:
        return _not_found()
    async with request.app.state.app_pool.connection() as conn:
        rec = await get_execution_record(conn, ctx.session_id, rid)
    return _detail_from_stored(rec) if rec else _not_found()

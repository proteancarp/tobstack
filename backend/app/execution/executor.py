"""Query Executor (Requirements 4.1 to 4.12, 5.1, 5.2, 7.1, 14.12).

Order of operations for one submission:
  limiter admission -> length/parse/validate -> audit -> execute (only if valid
  and admitted) -> append one Execution_Record in a single lab_app transaction.

Learner SQL runs on the lab_learner_ro pool in a read-only transaction with
statement, lock and idle timeouts, a pinned search_path and a server-side cursor
that fetches at most 501 rows. Nothing here logs query text; log entries carry
only a truncated hash of the session id, the outcome and the duration.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import psycopg
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

from app.audit.core import AuditOutcome, AuditResult, audit_validated
from app.execution.errors import LearnerError, sanitize_db_error
from app.execution.rate_limiter import SlidingWindowLimiter
from app.execution.repository import NewExecutionRecord, insert_execution_record
from app.execution.results import ROW_CAP, apply_row_cap
from app.logging_policy import log_event, session_ref
from app.sql.validator import validate_sql

log = logging.getLogger("tobstack.executor")

STATEMENT_TIMEOUT_MS = 5000
LOCK_TIMEOUT_MS = 2000
IDLE_IN_TRANSACTION_TIMEOUT_MS = 6000

OUTCOME_SUCCESS = "success"
OUTCOME_ERROR = "error"
OUTCOME_REJECTED = "rejected"
OUTCOME_TIMEOUT = "timeout"
OUTCOME_RATE_LIMITED = "rate_limited"

CONTEXT_INVESTIGATION = "investigation"
CONTEXT_TRANSFER = "transfer"


@dataclass(frozen=True)
class ExecutionResult:
    record_id: UUID
    context: str
    submitted_at: datetime
    outcome: str
    columns: list[str] | None
    rows: list[tuple] | None  # at most 500
    row_count_returned: int | None
    truncated: bool
    total_row_count: int | None  # exact when not truncated; None when unknown
    duration_ms: int
    error_message: str | None  # learner-safe text only
    retry_after_s: int | None
    audit: AuditResult
    rejection_category: str | None = None


# Called inside the lab_app transaction that appends the Execution_Record, after the
# insert. Task 17.1 uses it to append the transfer_attempts row atomically.
RecordHook = Callable[[AsyncConnection, UUID, ExecutionResult], Awaitable[None]]


def _rate_limit_message(retry_after_s: int) -> str:
    return (
        "Too many queries in the last minute (limit 30). "
        f"Wait {retry_after_s} second{'s' if retry_after_s != 1 else ''} and try again."
    )


@dataclass(frozen=True)
class _Run:
    outcome: str
    columns: list[str] | None = None
    rows: list[tuple] | None = None
    row_count_returned: int | None = None
    truncated: bool = False
    total_row_count: int | None = None
    error_message: str | None = None


class QueryExecutor:
    def __init__(
        self,
        learner_pool: AsyncConnectionPool,
        app_pool: AsyncConnectionPool,
        limiter: SlidingWindowLimiter,
        max_query_chars: int = 20_000,
        statement_timeout_ms: int = STATEMENT_TIMEOUT_MS,
    ) -> None:
        self._learner_pool = learner_pool
        self._app_pool = app_pool
        self._limiter = limiter
        self._max_chars = max_query_chars
        self._statement_timeout_ms = int(statement_timeout_ms)

    async def execute(
        self,
        session_id: UUID,
        sql_text: str,
        context: str = CONTEXT_INVESTIGATION,
        on_record: RecordHook | None = None,
    ) -> ExecutionResult:
        submitted_at = datetime.now(UTC)
        t0 = time.perf_counter()

        # 1. Admission: every submission reaching here is presented to the limiter.
        admission = await self._limiter.admit(session_id)

        # 2-3. Validate (includes length and parse) and audit. Both are local and
        # deterministic, so they also run for rate-limited submissions.
        validation = validate_sql(sql_text, self._max_chars)
        audit = audit_validated(validation)

        retry_after: int | None = None
        rejection_category: str | None = None
        if not admission.admitted:
            retry_after = max(1, int(admission.retry_after_s or 1))
            run = _Run(OUTCOME_RATE_LIMITED, error_message=_rate_limit_message(retry_after))
            if not validation.ok and validation.category is not None:
                rejection_category = validation.category.value
        elif not validation.ok:
            rejection_category = validation.category.value if validation.category else None
            run = _Run(OUTCOME_REJECTED, error_message=validation.message)
        else:
            run = await self._run_learner_sql(sql_text)

        duration_ms = int((time.perf_counter() - t0) * 1000)
        record_id = uuid4()
        result = ExecutionResult(
            record_id=record_id,
            context=context,
            submitted_at=submitted_at,
            outcome=run.outcome,
            columns=run.columns,
            rows=run.rows,
            row_count_returned=run.row_count_returned,
            truncated=run.truncated,
            total_row_count=run.total_row_count,
            duration_ms=duration_ms,
            error_message=run.error_message,
            retry_after_s=retry_after,
            audit=audit,
            rejection_category=rejection_category,
        )

        # 4. Append exactly one Execution_Record (and any transfer attempt) atomically.
        await self._persist(session_id, sql_text, result, on_record)

        log_event("execution", session_ref=session_ref(session_id), outcome=result.outcome,
                  duration_ms=duration_ms, logger=log)
        return result

    async def _run_learner_sql(self, sql_text: str) -> _Run:
        try:
            async with self._learner_pool.connection() as conn:
                try:
                    return await self._run_in_transaction(conn, sql_text)
                finally:
                    # Never commit anything learner-submitted; also releases the cursor.
                    await conn.rollback()
        except psycopg.Error as exc:
            err = sanitize_db_error(exc)
            return _error_run(err)
        except Exception as exc:  # pool exhaustion, connection loss, etc.
            log.warning("learner execution failure type=%s", type(exc).__name__)
            return _error_run(sanitize_db_error(sqlstate=None))

    async def _run_in_transaction(self, conn: AsyncConnection, sql_text: str) -> _Run:
        # SET TRANSACTION must be the first statement of the transaction.
        await conn.execute("SET TRANSACTION READ ONLY")
        await conn.execute(f"SET LOCAL statement_timeout = '{self._statement_timeout_ms}ms'")
        await conn.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT_MS}ms'")
        await conn.execute(
            f"SET LOCAL idle_in_transaction_session_timeout = '{IDLE_IN_TRANSACTION_TIMEOUT_MS}ms'"
        )
        await conn.execute("SET LOCAL search_path = case_data")
        async with conn.cursor(name=f"learner_{uuid4().hex}") as cur:
            await cur.execute(sql_text)  # no params, so '%' is literal
            raw = await cur.fetchmany(ROW_CAP + 1)
            columns = [d.name for d in (cur.description or [])]
        capped = apply_row_cap(raw, ROW_CAP)
        return _Run(
            OUTCOME_SUCCESS,
            columns=columns,
            rows=[tuple(r) for r in capped.rows],
            row_count_returned=capped.row_count_returned,
            truncated=capped.truncated,
            total_row_count=capped.total_row_count,
        )

    async def _persist(
        self,
        session_id: UUID,
        sql_text: str,
        result: ExecutionResult,
        on_record: RecordHook | None,
    ) -> None:
        audit = result.audit
        rec = NewExecutionRecord(
            id=result.record_id,
            session_id=session_id,
            context=result.context,
            query_text=sql_text,
            submitted_at=result.submitted_at,
            outcome=result.outcome,
            duration_ms=result.duration_ms,
            row_count=result.row_count_returned,
            truncated=result.truncated,
            total_row_count=result.total_row_count,
            error_message=result.error_message,
            columns=result.columns,
            rows=[list(r) for r in result.rows] if result.rows is not None else None,
            audit_outcome=audit.outcome.value,
            audit_unsupported_reason=(
                audit.unsupported_reason if audit.outcome is AuditOutcome.UNSUPPORTED else None
            ),
            audit_findings=[
                {"rule_id": f.rule_id, "matched_part": f.matched_part, "reason": f.reason}
                for f in audit.findings
            ],
            audit_inconclusive=list(audit.inconclusive_rules),
            retry_after_s=result.retry_after_s,
        )
        async with self._app_pool.connection() as conn, conn.transaction():
            await insert_execution_record(conn, rec)
            if on_record is not None:
                await on_record(conn, result.record_id, result)


def _error_run(err: LearnerError) -> _Run:
    outcome = OUTCOME_TIMEOUT if err.is_timeout else OUTCOME_ERROR
    message = err.message if not err.detail else f"{err.message} ({err.detail})"
    return _Run(outcome, error_message=message)


def make_pool(conninfo: str, *, max_size: int = 8, min_size: int = 1) -> AsyncConnectionPool:
    """Unopened async pool; the caller awaits ``pool.open()`` / ``pool.close()``.

    Learner pool max_size must stay below the lab_learner_ro connection limit (10).
    """
    kwargs: dict[str, Any] = {"autocommit": False}
    return AsyncConnectionPool(
        conninfo, min_size=min_size, max_size=max_size, open=False, kwargs=kwargs
    )

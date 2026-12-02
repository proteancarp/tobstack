"""Transfer Service (Requirements 11.1, 11.5 to 11.11, 11.13).

start: idempotent insert of the session's single transfer_starts row, only with a matched
report of the same session. "Transfer Phase started" is that row's existence and nothing else.

submit_answer: runs the SQL through the Query Executor in transfer context. The Execution_Record
and the transfer_attempts row are appended in the same lab_app transaction (executor hook), so
neither exists without the other, for every outcome. The reference result comes from the startup
Reference_Computation cache and is never serialised.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.case.reveal import FiguresNotLoadedError, segment_reference_for_comparison
from app.execution.executor import CONTEXT_TRANSFER, ExecutionResult, QueryExecutor
from app.transfer.classify import TransferClassification, classify_transfer
from app.transfer.repository import TransferRepository


class TransferLocked(Exception):
    """No matched report in this session, so the Transfer_Challenge cannot be started."""


class TransferNotStarted(Exception):
    """An answer was submitted before the Transfer Phase started."""


@dataclass(frozen=True)
class TransferStatus:
    started_at: datetime
    report_submission_id: UUID
    newly_started: bool


@dataclass(frozen=True)
class TransferAnswerResult:
    execution: ExecutionResult
    classification: TransferClassification
    attempt_count: int


class TransferService:
    def __init__(self, app_pool, executor: QueryExecutor) -> None:
        self._pool = app_pool
        self._executor = executor

    async def start(self, session_id: UUID) -> TransferStatus:
        async with self._pool.connection() as conn, conn.transaction():
            repo = TransferRepository(conn, session_id)
            existing = await repo.get_start()
            if existing is not None:
                return TransferStatus(existing.started_at, existing.report_submission_id, False)
            report_id = await repo.find_matched_report_id()
            if report_id is None:
                raise TransferLocked
            inserted = await repo.insert_start_if_absent(report_id)
            row = await repo.get_start()
            assert row is not None
            return TransferStatus(row.started_at, row.report_submission_id, inserted)

    async def is_unlocked(self, session_id: UUID) -> bool:
        async with self._pool.connection() as conn:
            return await TransferRepository(conn, session_id).find_matched_report_id() is not None

    async def list_attempts(self, session_id: UUID):
        async with self._pool.connection() as conn:
            return await TransferRepository(conn, session_id).list_attempts()

    async def is_started(self, session_id: UUID) -> bool:
        async with self._pool.connection() as conn:
            return await TransferRepository(conn, session_id).get_start() is not None

    async def attempt_count(self, session_id: UUID) -> int:
        async with self._pool.connection() as conn:
            return await TransferRepository(conn, session_id).attempt_count()

    async def submit_answer(self, session_id: UUID, sql_text: str) -> TransferAnswerResult:
        if not await self.is_started(session_id):
            raise TransferNotStarted
        reference = segment_reference_for_comparison()
        if reference is None:
            raise FiguresNotLoadedError("case figures have not been computed")

        holder: list[TransferClassification] = []
        counts: list[int] = []

        async def hook(conn, record_id: UUID, result: ExecutionResult) -> None:
            cls = classify_transfer(result, reference)
            repo = TransferRepository(conn, session_id)
            await repo.insert_attempt(
                execution_record_id=record_id, outcome=cls.outcome,
                structural_issue=cls.structural_issue,
                differing_segments=list(cls.differing_segments) if cls.differing_segments else None)
            holder.append(cls)
            counts.append(await repo.attempt_count())

        result = await self._executor.execute(
            session_id, sql_text, context=CONTEXT_TRANSFER, on_record=hook)
        return TransferAnswerResult(result, holder[0], counts[0])

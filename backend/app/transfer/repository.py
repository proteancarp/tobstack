"""Append-only, session-scoped persistence for the Transfer Phase (lab_app: SELECT/INSERT)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from app.sessions.repository_base import SessionScopedRepository


@dataclass(frozen=True)
class StoredTransferAttempt:
    id: UUID
    execution_record_id: UUID
    outcome: str
    structural_issue: str | None
    differing_segments: list[str]
    attempted_at: datetime


@dataclass(frozen=True)
class StoredTransferStart:
    session_id: UUID
    started_at: datetime
    report_submission_id: UUID


class TransferRepository(SessionScopedRepository):
    def __init__(self, conn: AsyncConnection, session_id: UUID) -> None:
        super().__init__(session_id)
        self.conn = conn

    async def find_matched_report_id(self) -> UUID | None:
        cur = await self.conn.execute(
            "SELECT id FROM app.report_submissions WHERE session_id = %s AND outcome = 'matched' "
            "ORDER BY submitted_at, id LIMIT 1", (self.session_id,))
        row = await cur.fetchone()
        return row[0] if row else None

    async def get_start(self) -> StoredTransferStart | None:
        cur = await self.conn.execute(
            "SELECT session_id, started_at, report_submission_id FROM app.transfer_starts "
            "WHERE session_id = %s", (self.session_id,))
        row = await cur.fetchone()
        return StoredTransferStart(*row) if row else None

    async def insert_start_if_absent(self, report_submission_id: UUID) -> bool:
        """Idempotent: True when this call inserted the row."""
        cur = await self.conn.execute(
            "INSERT INTO app.transfer_starts (session_id, report_submission_id, report_outcome) "
            "VALUES (%s, %s, 'matched') ON CONFLICT (session_id) DO NOTHING",
            (self.session_id, report_submission_id))
        return cur.rowcount == 1

    async def insert_attempt(self, *, execution_record_id: UUID, outcome: str,
                             structural_issue: str | None,
                             differing_segments: list[str] | None) -> UUID:
        aid = uuid4()
        await self.conn.execute(
            "INSERT INTO app.transfer_attempts (id, session_id, execution_record_id, outcome, "
            "structural_issue, differing_segments_json) VALUES (%s,%s,%s,%s,%s,%s)",
            (aid, self.session_id, execution_record_id, outcome, structural_issue,
             Jsonb(differing_segments) if differing_segments is not None else None))
        return aid

    async def attempt_count(self) -> int:
        cur = await self.conn.execute(
            "SELECT count(*) FROM app.transfer_attempts WHERE session_id = %s", (self.session_id,))
        return (await cur.fetchone())[0]

    async def list_attempts(self) -> list[StoredTransferAttempt]:
        cur = await self.conn.execute(
            "SELECT id, execution_record_id, outcome, structural_issue, differing_segments_json, "
            "attempted_at FROM app.transfer_attempts WHERE session_id = %s "
            "ORDER BY attempted_at, id", (self.session_id,))
        return [StoredTransferAttempt(r[0], r[1], r[2], r[3], list(r[4] or []), r[5])
                for r in await cur.fetchall()]

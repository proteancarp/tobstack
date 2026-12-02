"""Session-scoped, append-only access to app.assistance_records (lab_app: SELECT/INSERT)."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.assistance.catalogue import Phase


@dataclass(frozen=True)
class AssistanceRecord:
    id: UUID
    phase: Phase
    stage: str
    tier: int
    hint_id: str
    revealed_at: datetime


class AssistanceRepository:
    """All methods take the session_id and operate on one connection/transaction."""

    def __init__(self, conn: AsyncConnection, session_id: UUID) -> None:
        if not isinstance(session_id, UUID):
            raise TypeError("session_id (UUID) is required")
        self._conn = conn
        self.session_id = session_id

    async def lock(self) -> None:
        """Serialise hint requests of this session for the current transaction."""
        await self._conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                                 (f"assistance:{self.session_id}",))

    async def list_records(self, phase: Phase | None = None) -> list[AssistanceRecord]:
        sql = ("SELECT id, phase, stage, tier, hint_id, revealed_at FROM app.assistance_records "
               "WHERE session_id = %s")
        params: list = [self.session_id]
        if phase is not None:
            sql += " AND phase = %s"
            params.append(phase.value)
        async with self._conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(sql + " ORDER BY revealed_at, id", params)
            rows = await cur.fetchall()
        return [AssistanceRecord(r["id"], Phase(r["phase"]), r["stage"], r["tier"],
                                 r["hint_id"], r["revealed_at"]) for r in rows]

    async def transfer_started(self) -> bool:
        cur = await self._conn.execute(
            "SELECT 1 FROM app.transfer_starts WHERE session_id = %s", (self.session_id,))
        return await cur.fetchone() is not None

    async def append(self, phase: Phase, stage: str, tier: int, hint_id: str) -> UUID:
        rid = uuid.uuid4()
        await self._conn.execute(
            "INSERT INTO app.assistance_records (id, session_id, phase, stage, tier, hint_id) "
            "VALUES (%s,%s,%s,%s,%s,%s)",
            (rid, self.session_id, phase.value, stage, tier, hint_id))
        return rid

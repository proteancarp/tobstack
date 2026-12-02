"""Append-only, session-scoped persistence for AI_Consent events (lab_app: SELECT/INSERT only)."""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.sessions.repository_base import SessionScopedRepository


class ConsentRepository(SessionScopedRepository):
    def __init__(self, conn: AsyncConnection, session_id: UUID) -> None:
        super().__init__(session_id)
        self.conn = conn

    async def insert_event(self, decision: str) -> tuple[UUID, datetime]:
        eid, at = uuid4(), datetime.now(timezone.utc)
        await self.conn.execute(
            "INSERT INTO app.consent_events (id, session_id, decision, recorded_at) "
            "VALUES (%s,%s,%s,%s)", (eid, self.session_id, decision, at))
        return eid, at

    async def latest_decision(self) -> str | None:
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT decision FROM app.consent_events WHERE session_id=%s "
                "ORDER BY recorded_at DESC, id DESC LIMIT 1", (self.session_id,))
            row = await cur.fetchone()
        return row["decision"] if row else None

    async def list_events(self) -> list[dict]:
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT id, decision, recorded_at FROM app.consent_events WHERE session_id=%s "
                "ORDER BY recorded_at, id", (self.session_id,))
            return await cur.fetchall()

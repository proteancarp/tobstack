"""Session Service: create, resolve and touch sessions (lab_app role).

sessions.id is internal and never sent to the browser. "Transfer Phase started" is read
only from the existence of the session's app.transfer_starts row.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.sessions.cookies import generate_token, hash_token

TOUCH_INTERVAL_S = 60


@dataclass(frozen=True)
class SessionContext:
    session_id: UUID                      # internal; never serialised to the browser
    created_at: datetime
    last_active_at: datetime
    transfer_started_at: datetime | None  # from app.transfer_starts

    @property
    def transfer_started(self) -> bool:
        return self.transfer_started_at is not None


_SELECT = (
    "SELECT s.id, s.created_at, s.last_active_at, t.started_at AS transfer_started_at "
    "FROM app.sessions s LEFT JOIN app.transfer_starts t ON t.session_id = s.id "
)


def _ctx(row: dict) -> SessionContext:
    return SessionContext(session_id=row["id"], created_at=row["created_at"],
                          last_active_at=row["last_active_at"],
                          transfer_started_at=row["transfer_started_at"])


class SessionService:
    def __init__(self, app_pool: AsyncConnectionPool) -> None:
        self._pool = app_pool

    async def create_session(self) -> tuple[SessionContext, str]:
        """New session; returns the context and the plaintext token (set it in the cookie)."""
        token = generate_token()
        token_hash = hash_token(token)
        sid = uuid.uuid4()
        async with self._pool.connection() as conn:
            await conn.execute("INSERT INTO app.sessions (id, token_hash) VALUES (%s, %s)",
                               (sid, token_hash))
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(_SELECT + "WHERE s.id = %s", (sid,))
                row = await cur.fetchone()
        assert row is not None
        return _ctx(row), token

    async def resolve_session(self, token: str | None) -> SessionContext | None:
        """The session for a cookie token, or None when missing, malformed or unknown."""
        token_hash = hash_token(token) if token else None
        if token_hash is None:
            return None
        async with self._pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(_SELECT + "WHERE s.token_hash = %s", (token_hash,))
            row = await cur.fetchone()
        return _ctx(row) if row else None

    async def touch(self, session_id: UUID) -> bool:
        """Set last_active_at = now() at most once per minute. True when it was updated."""
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "UPDATE app.sessions SET last_active_at = now() WHERE id = %s "
                "AND last_active_at < now() - make_interval(secs => %s)",
                (session_id, TOUCH_INTERVAL_S))
            return cur.rowcount == 1

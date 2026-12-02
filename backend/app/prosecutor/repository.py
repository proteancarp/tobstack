"""Append-only, session-scoped persistence for challenges (lab_app: SELECT/INSERT only).

Challenges are never Assistance_Records and never touch app.assistance_records (8.21).
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.sessions.repository_base import SessionScopedRepository

SOURCE_LABELS = {"ai": "AI-generated", "scripted": "Scripted"}

_COLS = ("id, session_id, reasoning_node_id, source, fallback_reason, challenge_kind, text, "
         "evidence_refs_json, created_at")


@dataclass(frozen=True)
class StoredChallenge:
    id: UUID
    reasoning_node_id: UUID
    source: str                 # 'ai' | 'scripted'
    fallback_reason: str | None
    challenge_kind: str
    text: str
    evidence_refs: list[dict[str, Any]]
    created_at: datetime

    @property
    def label(self) -> str:
        """Shown before the learner reads the challenge (8.12)."""
        return SOURCE_LABELS[self.source]


def _row(r: dict) -> StoredChallenge:
    refs = r["evidence_refs_json"]
    if isinstance(refs, str):
        refs = json.loads(refs)
    return StoredChallenge(r["id"], r["reasoning_node_id"], r["source"], r["fallback_reason"],
                           r["challenge_kind"], r["text"], list(refs or []), r["created_at"])


class ChallengeRepository(SessionScopedRepository):
    def __init__(self, conn: AsyncConnection, session_id: UUID) -> None:
        super().__init__(session_id)
        self.conn = conn

    async def insert(self, node_id: UUID, source: str, fallback_reason: str | None,
                     challenge_kind: str, text: str,
                     evidence_refs: list[dict[str, Any]]) -> StoredChallenge:
        cid, created = uuid4(), datetime.now(timezone.utc)
        await self.conn.execute(
            f"INSERT INTO app.challenges ({_COLS}) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (cid, self.session_id, node_id, source, fallback_reason, challenge_kind, text,
             Jsonb(evidence_refs), created))
        return StoredChallenge(cid, node_id, source, fallback_reason, challenge_kind, text,
                               evidence_refs, created)

    async def list_for_node(self, node_id: UUID | None = None) -> list[StoredChallenge]:
        sql = f"SELECT {_COLS} FROM app.challenges WHERE session_id=%s"
        params: list = [self.session_id]
        if node_id is not None:
            sql += " AND reasoning_node_id=%s"
            params.append(node_id)
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(sql + " ORDER BY created_at, id", params)
            return [_row(r) for r in await cur.fetchall()]

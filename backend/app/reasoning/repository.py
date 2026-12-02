"""Append-only, session-scoped persistence for the Reasoning_Graph (lab_app: SELECT/INSERT only)."""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.reasoning.models import EvidenceLink, ReasoningEdge, ReasoningNode
from app.sessions.repository_base import SessionScopedRepository

_NODE_COLS = "id, session_id, node_type, claim, rationale, confidence, status, created_at"


def _node(r: dict) -> ReasoningNode:
    return ReasoningNode(**r)


class ReasoningRepository(SessionScopedRepository):
    def __init__(self, conn: AsyncConnection, session_id: UUID) -> None:
        super().__init__(session_id)
        self.conn = conn

    async def insert_node(self, node_type: str, claim: str | None, rationale: str | None,
                          confidence: str | None, status: str | None) -> ReasoningNode:
        node_id = uuid4()
        created = datetime.now(timezone.utc)
        await self.conn.execute(
            f"INSERT INTO app.reasoning_nodes ({_NODE_COLS}) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (node_id, self.session_id, node_type, claim, rationale, confidence, status, created))
        return ReasoningNode(node_id, self.session_id, node_type, claim, rationale,
                             confidence, status, created)

    async def insert_edge(self, from_id: UUID, to_id: UUID, relationship: str) -> ReasoningEdge:
        eid = uuid4()
        await self.conn.execute(
            "INSERT INTO app.reasoning_edges (id, session_id, from_node_id, to_node_id, "
            "relationship) VALUES (%s,%s,%s,%s,%s)",
            (eid, self.session_id, from_id, to_id, relationship))
        return ReasoningEdge(eid, from_id, to_id, relationship)

    async def get_node(self, node_id: UUID) -> ReasoningNode | None:
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                f"SELECT {_NODE_COLS} FROM app.reasoning_nodes WHERE session_id=%s AND id=%s",
                (self.session_id, node_id))
            row = await cur.fetchone()
        return _node(row) if row else None

    async def list_nodes(self) -> list[ReasoningNode]:
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                f"SELECT {_NODE_COLS} FROM app.reasoning_nodes WHERE session_id=%s "
                "ORDER BY created_at, id", (self.session_id,))
            return [_node(r) for r in await cur.fetchall()]

    async def list_edges(self) -> list[ReasoningEdge]:
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT id, from_node_id, to_node_id, relationship FROM app.reasoning_edges "
                "WHERE session_id=%s", (self.session_id,))
            return [ReasoningEdge(**r) for r in await cur.fetchall()]

    async def insert_evidence_link(self, node_id: UUID, execution_record_id: UUID,
                                   note: str) -> EvidenceLink:
        lid = uuid4()
        created = datetime.now(timezone.utc)
        await self.conn.execute(
            "INSERT INTO app.evidence_links (id, session_id, reasoning_node_id, "
            "execution_record_id, note, created_at) VALUES (%s,%s,%s,%s,%s,%s)",
            (lid, self.session_id, node_id, execution_record_id, note, created))
        return EvidenceLink(lid, node_id, execution_record_id, note, created)

    async def list_evidence_links(self, node_id: UUID | None = None) -> list[EvidenceLink]:
        sql = ("SELECT id, reasoning_node_id, execution_record_id, note, created_at "
               "FROM app.evidence_links WHERE session_id=%s")
        params: list = [self.session_id]
        if node_id is not None:
            sql += " AND reasoning_node_id=%s"
            params.append(node_id)
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(sql + " ORDER BY created_at, id", params)
            return [EvidenceLink(**r) for r in await cur.fetchall()]

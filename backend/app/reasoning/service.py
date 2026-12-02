"""Hypothesis / Reasoning Graph service (design.md; Requirements 6.1 to 6.9).

Everything appends rows; nothing is updated or deleted. Nothing here is called by query
execution, so a SQL run never creates a Reasoning_Node (6.6). All lookups use (session_id, id);
another session's id and a nonexistent id both raise NotFoundError.
"""
from __future__ import annotations

from uuid import UUID

from app.execution.repository import get_execution_record
from app.reasoning.models import (
    HYPOTHESIS_NODE_TYPES, EvidenceLink, GraphNodeView, ReasoningGraph, ReasoningNode,
    ValidationError, derive_current_status, validate_hypothesis_input, validate_note,
    validate_status_change,
)
from app.reasoning.repository import ReasoningRepository
from app.sessions.repository_base import NotFoundError


class ReasoningService:
    def __init__(self, pool) -> None:
        self._pool = pool

    async def _hypothesis_node(self, repo: ReasoningRepository, node_id: UUID) -> ReasoningNode:
        node = repo.require(await repo.get_node(node_id))
        if node.node_type not in HYPOTHESIS_NODE_TYPES:
            raise ValidationError("This action applies to a hypothesis, not a status record.")
        return node

    async def create_hypothesis(self, session_id: UUID, claim: str | None,
                                rationale: str | None, confidence: str | None) -> ReasoningNode:
        c, r, conf = validate_hypothesis_input(claim, rationale, confidence)
        async with self._pool.connection() as conn, conn.transaction():
            return await ReasoningRepository(conn, session_id).insert_node(
                "hypothesis", c, r, conf, "Open")

    async def link_evidence(self, session_id: UUID, node_id: UUID,
                            execution_record_ids: list[UUID], note: str | None) -> list[EvidenceLink]:
        n = validate_note(note)
        if not execution_record_ids:
            raise ValidationError("Choose at least one query record to link.")
        async with self._pool.connection() as conn, conn.transaction():
            repo = ReasoningRepository(conn, session_id)
            repo.require(await repo.get_node(node_id))
            links = []
            for rid in execution_record_ids:
                if await get_execution_record(conn, session_id, rid) is None:
                    raise NotFoundError
                links.append(await repo.insert_evidence_link(node_id, rid, n))
            return links

    async def change_status(self, session_id: UUID, node_id: UUID, new_status: str,
                            evidence_link_ids: list[UUID], interpretation: str | None
                            ) -> ReasoningNode:
        async with self._pool.connection() as conn, conn.transaction():
            repo = ReasoningRepository(conn, session_id)
            await self._hypothesis_node(repo, node_id)
            own = {l.id: l for l in await repo.list_evidence_links(node_id)}
            cited = []
            for lid in evidence_link_ids or []:
                if lid not in own:
                    raise NotFoundError
                cited.append(own[lid])
            text = validate_status_change(new_status, len(cited), interpretation)
            status_node = await repo.insert_node("status_change", None, text, None, new_status)
            await repo.insert_edge(
                node_id, status_node.id,
                "supported_by" if new_status == "Supported" else "falsified_by")
            for l in cited:  # show the evidence on the status node too
                await repo.insert_evidence_link(status_node.id, l.execution_record_id, l.note)
            return status_node

    async def revise_hypothesis(self, session_id: UUID, prior_node_id: UUID, claim: str | None,
                                rationale: str | None, confidence: str | None) -> ReasoningNode:
        c, r, conf = validate_hypothesis_input(claim, rationale, confidence)
        async with self._pool.connection() as conn, conn.transaction():
            repo = ReasoningRepository(conn, session_id)
            await self._hypothesis_node(repo, prior_node_id)
            node = await repo.insert_node("revision", c, r, conf, "Open")
            await repo.insert_edge(node.id, prior_node_id, "revised_from")
            return node

    async def start_branch(self, session_id: UUID, after_falsified_node_id: UUID,
                           claim: str | None, rationale: str | None, confidence: str | None
                           ) -> ReasoningNode:
        c, r, conf = validate_hypothesis_input(claim, rationale, confidence)
        async with self._pool.connection() as conn, conn.transaction():
            repo = ReasoningRepository(conn, session_id)
            await self._hypothesis_node(repo, after_falsified_node_id)
            if await self._current_status(repo, after_falsified_node_id) != "Falsified":
                raise ValidationError("A new branch can only start after a hypothesis is Falsified.")
            node = await repo.insert_node("branch", c, r, conf, "Open")
            await repo.insert_edge(node.id, after_falsified_node_id, "branched_from")
            return node

    @staticmethod
    async def _current_status(repo: ReasoningRepository, node_id: UUID) -> str | None:
        return derive_current_status(node_id, await repo.list_nodes(), await repo.list_edges())

    async def get_graph(self, session_id: UUID) -> ReasoningGraph:
        async with self._pool.connection() as conn:
            repo = ReasoningRepository(conn, session_id)
            nodes, edges = await repo.list_nodes(), await repo.list_edges()
            links = await repo.list_evidence_links()
        views = []
        for n in nodes:
            status = (derive_current_status(n.id, nodes, edges)
                      if n.node_type in HYPOTHESIS_NODE_TYPES else n.status)
            views.append(GraphNodeView(n, status,
                                       [l for l in links if l.reasoning_node_id == n.id]))
        return ReasoningGraph(views, edges)

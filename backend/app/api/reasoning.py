"""Reasoning endpoints (Requirements 6.1 to 6.5, 6.7, 6.9). All mutations are POST."""
from __future__ import annotations

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.reasoning.models import (EvidenceLink, ReasoningEdge, ReasoningError, ReasoningGraph,
                                  ReasoningNode)
from app.reasoning.service import ReasoningService
from app.sessions.deps import current_session, existing_session
from app.sessions.repository_base import NOT_FOUND_BODY, NOT_FOUND_STATUS, NotFoundError
from app.sessions.service import SessionContext

router = APIRouter(prefix="/api", tags=["reasoning"])


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HypothesisRequest(_In):
    claim: str | None = Field(None, max_length=2000)
    rationale: str | None = Field(None, max_length=5000)
    confidence: str | None = Field(None, max_length=20)


class EvidenceRequest(_In):
    execution_record_ids: list[str] = Field(default_factory=list, max_length=50)
    note: str | None = Field(None, max_length=5000)


class StatusRequest(_In):
    status: str = Field(max_length=20)
    evidence_link_ids: list[str] = Field(default_factory=list, max_length=50)
    interpretation: str | None = Field(None, max_length=5000)


class NodeOut(BaseModel):
    id: str
    node_type: str
    claim: str | None
    rationale: str | None
    confidence: str | None
    status: str | None
    created_at: datetime


class EvidenceLinkOut(BaseModel):
    id: str
    reasoning_node_id: str
    execution_record_id: str
    note: str
    created_at: datetime


class EdgeOut(BaseModel):
    id: str
    from_node_id: str
    to_node_id: str
    relationship: str


class GraphNodeOut(NodeOut):
    current_status: str | None
    evidence_links: list[EvidenceLinkOut]


class GraphOut(BaseModel):
    nodes: list[GraphNodeOut]
    edges: list[EdgeOut]


class EvidenceResponse(BaseModel):
    links: list[EvidenceLinkOut]


def _node(n: ReasoningNode) -> dict:
    return dict(id=str(n.id), node_type=n.node_type, claim=n.claim, rationale=n.rationale,
                confidence=n.confidence, status=n.status, created_at=n.created_at)


def _link(l: EvidenceLink) -> EvidenceLinkOut:
    return EvidenceLinkOut(id=str(l.id), reasoning_node_id=str(l.reasoning_node_id),
                           execution_record_id=str(l.execution_record_id), note=l.note,
                           created_at=l.created_at)


def _edge(e: ReasoningEdge) -> EdgeOut:
    return EdgeOut(id=str(e.id), from_node_id=str(e.from_node_id),
                   to_node_id=str(e.to_node_id), relationship=e.relationship)


def _graph(g: ReasoningGraph) -> GraphOut:
    return GraphOut(
        nodes=[GraphNodeOut(**_node(v.node), current_status=v.current_status,
                            evidence_links=[_link(l) for l in v.evidence_links])
               for v in g.nodes],
        edges=[_edge(e) for e in g.edges])


def _not_found() -> JSONResponse:
    return JSONResponse(NOT_FOUND_BODY, status_code=NOT_FOUND_STATUS)


def _invalid(exc: ReasoningError) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, status_code=422)


def _uuid(value: str) -> UUID:
    try:
        return UUID(value)
    except (ValueError, AttributeError, TypeError):
        raise NotFoundError from None


def _svc(request: Request) -> ReasoningService:
    return ReasoningService(request.app.state.app_pool)


@router.post("/hypotheses", response_model=NodeOut)
async def create_hypothesis(body: HypothesisRequest, request: Request,
                            ctx: SessionContext = Depends(current_session)):
    try:
        n = await _svc(request).create_hypothesis(
            ctx.session_id, body.claim, body.rationale, body.confidence)
    except ReasoningError as e:
        return _invalid(e)
    return NodeOut(**_node(n))


@router.post("/hypotheses/{node_id}/evidence", response_model=EvidenceResponse)
async def link_evidence(node_id: str, body: EvidenceRequest, request: Request,
                        ctx: SessionContext = Depends(current_session)):
    try:
        nid = _uuid(node_id)
        rids = [_uuid(r) for r in body.execution_record_ids]
        links = await _svc(request).link_evidence(ctx.session_id, nid, rids, body.note)
    except NotFoundError:
        return _not_found()
    except ReasoningError as e:
        return _invalid(e)
    return EvidenceResponse(links=[_link(l) for l in links])


@router.post("/hypotheses/{node_id}/status", response_model=NodeOut)
async def change_status(node_id: str, body: StatusRequest, request: Request,
                        ctx: SessionContext = Depends(current_session)):
    try:
        nid = _uuid(node_id)
        lids = [_uuid(l) for l in body.evidence_link_ids]
        n = await _svc(request).change_status(
            ctx.session_id, nid, body.status, lids, body.interpretation)
    except NotFoundError:
        return _not_found()
    except ReasoningError as e:  # includes EvidenceRequiredError (Requirement 6.9)
        return _invalid(e)
    return NodeOut(**_node(n))


@router.post("/hypotheses/{node_id}/revise", response_model=NodeOut)
async def revise(node_id: str, body: HypothesisRequest, request: Request,
                 ctx: SessionContext = Depends(current_session)):
    try:
        n = await _svc(request).revise_hypothesis(
            ctx.session_id, _uuid(node_id), body.claim, body.rationale, body.confidence)
    except NotFoundError:
        return _not_found()
    except ReasoningError as e:
        return _invalid(e)
    return NodeOut(**_node(n))


@router.post("/hypotheses/{node_id}/branch", response_model=NodeOut)
async def branch(node_id: str, body: HypothesisRequest, request: Request,
                 ctx: SessionContext = Depends(current_session)):
    try:
        n = await _svc(request).start_branch(
            ctx.session_id, _uuid(node_id), body.claim, body.rationale, body.confidence)
    except NotFoundError:
        return _not_found()
    except ReasoningError as e:
        return _invalid(e)
    return NodeOut(**_node(n))


@router.get("/reasoning-graph", response_model=GraphOut)
async def reasoning_graph(request: Request,
                          ctx: SessionContext | None = Depends(existing_session)):
    """No session cookie means no graph: empty, and no session is created."""
    if ctx is None:
        return GraphOut(nodes=[], edges=[])
    return _graph(await _svc(request).get_graph(ctx.session_id))

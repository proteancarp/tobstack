"""Pure models and rules for hypotheses and the Reasoning_Graph (Requirement 6)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Sequence
from uuid import UUID

CONFIDENCES = ("Low", "Medium", "High")
HYPOTHESIS_NODE_TYPES = ("hypothesis", "revision", "branch")
DECIDED_STATUSES = ("Supported", "Falsified")

EVIDENCE_REQUIRED_MESSAGE = (
    "Evidence is required: link at least one of your query records to this hypothesis "
    "before marking it Supported or Falsified."
)


class ReasoningError(Exception):
    """Learner-facing rule violation."""


class ValidationError(ReasoningError):
    pass


class EvidenceRequiredError(ReasoningError):
    def __init__(self, message: str = EVIDENCE_REQUIRED_MESSAGE) -> None:
        super().__init__(message)


@dataclass(frozen=True)
class ReasoningNode:
    id: UUID
    session_id: UUID
    node_type: str
    claim: str | None
    rationale: str | None
    confidence: str | None
    status: str | None
    created_at: datetime


@dataclass(frozen=True)
class ReasoningEdge:
    id: UUID
    from_node_id: UUID
    to_node_id: UUID
    relationship: str


@dataclass(frozen=True)
class EvidenceLink:
    id: UUID
    reasoning_node_id: UUID
    execution_record_id: UUID
    note: str
    created_at: datetime


@dataclass(frozen=True)
class GraphNodeView:
    node: ReasoningNode
    current_status: str | None  # derived for hypothesis-type nodes only
    evidence_links: list[EvidenceLink] = field(default_factory=list)


@dataclass(frozen=True)
class ReasoningGraph:
    nodes: list[GraphNodeView]
    edges: list[ReasoningEdge]


def _clean(value: str | None, name: str) -> str:
    if value is None or not value.strip():
        raise ValidationError(f"{name} is required.")
    return value.strip()


def validate_hypothesis_input(claim: str | None, rationale: str | None,
                              confidence: str | None) -> tuple[str, str, str]:
    """Requirement 6.1: claim, rationale and Confidence are all required."""
    c = _clean(claim, "A claim")
    r = _clean(rationale, "A rationale")
    if confidence not in CONFIDENCES:
        raise ValidationError("Confidence must be one of: Low, Medium, High.")
    return c, r, confidence


def validate_status_change(new_status: str, linked_evidence_count: int,
                           interpretation: str | None) -> str:
    """Requirements 6.3, 6.9: Supported/Falsified need evidence and an interpretation."""
    if new_status not in DECIDED_STATUSES:
        raise ValidationError("Status can only be changed to Supported or Falsified.")
    if linked_evidence_count < 1:
        raise EvidenceRequiredError()
    return _clean(interpretation, "An interpretation")


def validate_note(note: str | None) -> str:
    return _clean(note, "A note")


def derive_current_status(node_id: UUID, nodes: Sequence[ReasoningNode],
                          edges: Sequence[ReasoningEdge]) -> str | None:
    """Status of a hypothesis-type node = status of the latest appended node concerning it.

    Candidates: the node itself, status_change nodes it points at (supported_by/falsified_by),
    and 'Revised' when a revision node points back at it (revised_from).
    nodes must be in append order (created_at, then insertion).
    """
    by_id = {n.id: n for n in nodes}
    order = {n.id: i for i, n in enumerate(nodes)}
    candidates = [node_id]
    for e in edges:
        if e.from_node_id == node_id and e.relationship in ("supported_by", "falsified_by"):
            candidates.append(e.to_node_id)
    latest = max(candidates, key=lambda i: order[i])
    status = by_id[latest].status
    for e in edges:
        if (e.relationship == "revised_from" and e.to_node_id == node_id
                and order[e.from_node_id] > order[latest]):
            return "Revised"
    return status

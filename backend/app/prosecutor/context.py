"""ProsecutorContext: the minimal data sent to the AI_Provider for one challenge (Req 8.8, 8.9).

Contents: the current Hypothesis (claim, rationale, confidence), the linked query text, a result
summary (column names, row count, at most 10 sample rows) and the stored Audit_Outcome and
findings. Items carry opaque, context-local reference ids (H1, E1, F1...). The mapping to real
ids stays server-side in `ref_map` and is never part of the payload, so no session id or
internal UUID is sent. Task 14.3 uses `ref_map` to validate evidence refs.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence
from uuid import UUID

from app.execution.repository import StoredExecutionRecord, get_execution_record
from app.reasoning.models import HYPOTHESIS_NODE_TYPES, ReasoningNode, ValidationError
from app.reasoning.repository import ReasoningRepository

MAX_SAMPLE_ROWS = 10


@dataclass(frozen=True)
class FindingRef:
    ref: str
    rule_id: str
    matched_part: str
    reason: str


@dataclass(frozen=True)
class ExecutionRef:
    ref: str
    query_text: str
    outcome: str
    column_names: list[str]
    row_count: int | None
    sample_rows: list[list[Any]]
    audit_outcome: str
    audit_unsupported_reason: str | None
    audit_inconclusive_rules: list[str]
    findings: list[FindingRef]


@dataclass(frozen=True)
class HypothesisRef:
    ref: str
    claim: str
    rationale: str
    confidence: str


@dataclass(frozen=True)
class ProsecutorContext:
    hypothesis: HypothesisRef
    executions: list[ExecutionRef]
    # ref -> (kind, real id). Server-side only; excluded from to_payload().
    ref_map: dict[str, tuple[str, UUID]] = field(default_factory=dict, repr=False, compare=False)

    @property
    def audit_findings(self) -> list[FindingRef]:
        return [f for e in self.executions for f in e.findings]

    def known_refs(self) -> dict[str, str]:
        """ref id -> evidence type ('hypothesis'|'execution_record'|'audit_finding')."""
        return {ref: kind for ref, (kind, _id) in self.ref_map.items()}

    def to_payload(self) -> dict[str, Any]:
        """JSON-safe dict, the only form that may leave the system."""
        h = self.hypothesis
        return {
            "hypothesis": {"ref": h.ref, "claim": h.claim, "rationale": h.rationale,
                           "confidence": h.confidence},
            "executions": [
                {
                    "ref": e.ref,
                    "query_text": e.query_text,
                    "outcome": e.outcome,
                    "result_summary": {
                        "columns": e.column_names,
                        "row_count": e.row_count,
                        "sample_rows": e.sample_rows,
                    },
                    "audit": {
                        "outcome": e.audit_outcome,
                        "unsupported_reason": e.audit_unsupported_reason,
                        "inconclusive_rules": e.audit_inconclusive_rules,
                        "findings": [
                            {"ref": f.ref, "rule_id": f.rule_id,
                             "matched_part": f.matched_part, "reason": f.reason}
                            for f in e.findings
                        ],
                    },
                }
                for e in self.executions
            ],
        }


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    return str(value)


def build_context(node: ReasoningNode, linked_records: Sequence[StoredExecutionRecord]
                  ) -> ProsecutorContext:
    """Pure builder. `linked_records` must be exactly the records linked to `node`;
    duplicates are collapsed, anything else is never included."""
    if node.node_type not in HYPOTHESIS_NODE_TYPES:
        raise ValidationError("A challenge applies to a hypothesis.")
    ref_map: dict[str, tuple[str, UUID]] = {"H1": ("hypothesis", node.id)}
    hyp = HypothesisRef("H1", node.claim or "", node.rationale or "", node.confidence or "")

    executions: list[ExecutionRef] = []
    seen: set[UUID] = set()
    f_count = 0
    for rec in linked_records:
        if rec.id in seen:
            continue
        seen.add(rec.id)
        e_ref = f"E{len(executions) + 1}"
        ref_map[e_ref] = ("execution_record", rec.id)
        findings: list[FindingRef] = []
        for f in rec.audit_findings or []:
            f_count += 1
            f_ref = f"F{f_count}"
            ref_map[f_ref] = ("audit_finding", rec.id)
            findings.append(FindingRef(f_ref, str(f.get("rule_id", "")),
                                       str(f.get("matched_part", "")), str(f.get("reason", ""))))
        rows = rec.rows or []
        executions.append(ExecutionRef(
            ref=e_ref,
            query_text=rec.query_text,
            outcome=rec.outcome,
            column_names=[str(c) for c in (rec.columns or [])],
            row_count=rec.row_count,
            sample_rows=[_jsonable(list(r)) for r in rows[:MAX_SAMPLE_ROWS]],
            audit_outcome=rec.audit_outcome,
            audit_unsupported_reason=rec.audit_unsupported_reason,
            audit_inconclusive_rules=[str(r) for r in (rec.audit_inconclusive or [])],
            findings=findings,
        ))
    return ProsecutorContext(hyp, executions, ref_map)


async def build_context_for_node(pool, session_id: UUID, node_id: UUID) -> ProsecutorContext:
    """Load the node and only its linked Execution_Records (session-scoped), then build."""
    async with pool.connection() as conn:
        repo = ReasoningRepository(conn, session_id)
        node = repo.require(await repo.get_node(node_id))
        links = await repo.list_evidence_links(node_id)
        records: list[StoredExecutionRecord] = []
        for link in links:
            rec = await get_execution_record(conn, session_id, link.execution_record_id)
            if rec is not None:
                records.append(rec)
    return build_context(node, records)

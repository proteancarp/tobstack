"""Models for the Root_Cause_Report: Candidate_Cause_List, submission, response."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

ROOT_CAUSE_ID = "refund_fan_out_join"

# (id, learner-facing label). The Root_Cause plus each of the five defined Distractors.
# Distractor ids match the counterfactual checks in app.case.invariants / the Prosecutor probes.
CANDIDATE_CAUSES: tuple[tuple[str, str], ...] = (
    (ROOT_CAUSE_ID, "Refunds are joined to order items before they are summed, so each refund "
                    "is counted once per item row of its order"),
    ("non_eligible_order_status", "Orders that are not Completed (Cancelled, Pending, Failed) "
                                  "are included in the figure"),
    ("non_eligible_refund_status", "Refunds that are not Completed (Pending, Rejected, "
                                   "Cancelled) are deducted"),
    ("null_discount", "Order items with a NULL discount are handled wrongly"),
    ("refund_free_orders", "Completed orders without any refund are dropped or miscounted"),
    ("single_item_multi_refund", "Single-item orders with several refunds are miscounted"),
)
CAUSE_IDS = tuple(c for c, _ in CANDIDATE_CAUSES)
CAUSE_LABELS = dict(CANDIDATE_CAUSES)
DISTRACTOR_IDS = tuple(c for c in CAUSE_IDS if c != ROOT_CAUSE_ID)

OUTCOMES = ("rejected_incomplete", "figure_mismatch", "cause_mismatch", "both_mismatch", "matched")


@dataclass(frozen=True)
class MissingItem:
    code: str    # e.g. "hypothesis", "distractor:null_discount"
    label: str   # learner-facing


@dataclass(frozen=True)
class EvidenceRef:
    execution_record_id: UUID | None
    note: str | None = None


@dataclass(frozen=True)
class ReportSubmission:
    selected_cause: str | None
    explanation: str | None
    corrected_figure_minor_units: int | None
    supporting_evidence: list[EvidenceRef] = field(default_factory=list)
    distractor_evidence: dict[str, EvidenceRef] = field(default_factory=dict)


@dataclass(frozen=True)
class ReportEvaluation:
    outcome: str
    figure_matches: bool | None = None
    cause_matches: bool | None = None


@dataclass(frozen=True)
class ReportEvidenceView:
    role: str                    # supporting | distractor
    distractor_id: str | None
    execution_record_id: UUID
    note: str
    query_text: str
    columns: list[str] | None
    result_excerpt: list | None  # first rows only
    audit_outcome: str
    audit_findings: list[dict]


@dataclass(frozen=True)
class ReportHypothesisView:
    reasoning_node_id: UUID
    claim: str | None
    rationale: str | None
    confidence: str | None
    final_status: str


@dataclass(frozen=True)
class StoredReport:
    id: UUID
    session_id: UUID
    submitted_at: datetime
    outcome: str
    selected_cause: str | None
    explanation: str | None
    corrected_figure_minor_units: int | None
    missing_items: list[dict] | None
    figure_matches: bool | None
    cause_matches: bool | None


@dataclass(frozen=True)
class AssistanceSummary:
    investigation_level: str
    investigation_hints: list[dict]   # {hint_id, stage, tier}
    transfer_level: str               # "Not_Attempted" when the Transfer Phase has not begun
    transfer_hints: list[dict]


@dataclass(frozen=True)
class Revealed:
    reconciliation_minor_units: int
    discrepancy_minor_units: int


@dataclass(frozen=True)
class ReportResult:
    report: StoredReport
    message: str
    missing_items: list[MissingItem]
    hypotheses: list[ReportHypothesisView]
    evidence: list[ReportEvidenceView]
    assistance: AssistanceSummary
    revealed: Revealed | None       # only when outcome == matched (10.7)

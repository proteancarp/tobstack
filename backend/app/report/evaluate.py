"""Pure Root_Cause_Report completeness and comparison (Requirements 10.1, 10.2, 10.5)."""
from __future__ import annotations

from typing import Mapping, Sequence
from uuid import UUID

from app.report.models import (
    CAUSE_IDS, DISTRACTOR_IDS, EvidenceRef, MissingItem, ReportEvaluation, ROOT_CAUSE_ID,
)

DISTRACTOR_TITLES = {
    "non_eligible_order_status": "non-Completed order statuses",
    "non_eligible_refund_status": "non-Completed refund statuses",
    "null_discount": "NULL discounts",
    "refund_free_orders": "orders without refunds",
    "single_item_multi_refund": "single-item orders with several refunds",
}


def _blank(text: str | None) -> bool:
    return text is None or not text.strip()


def completeness(*, hypothesis_count: int, selected_cause: str | None, explanation: str | None,
                 corrected_figure: int | None, supporting_record_ids: Sequence[UUID | None],
                 distractor_evidence: Mapping[str, EvidenceRef]) -> list[MissingItem]:
    """Every missing required item, in a stable order (10.1, 10.2)."""
    missing: list[MissingItem] = []
    if hypothesis_count < 1:
        missing.append(MissingItem("hypothesis", "At least one recorded hypothesis"))
    if selected_cause not in CAUSE_IDS:
        missing.append(MissingItem("selected_cause", "A cause chosen from the list"))
    if _blank(explanation):
        missing.append(MissingItem("explanation", "A written explanation"))
    if not any(r is not None for r in supporting_record_ids):
        missing.append(MissingItem("supporting_evidence",
                                   "At least one supporting query record for your cause"))
    if isinstance(corrected_figure, bool) or not isinstance(corrected_figure, int):
        missing.append(MissingItem("corrected_figure",
                                   "Your corrected figure as a whole number of cents"))
    for d in DISTRACTOR_IDS:
        ev = distractor_evidence.get(d)
        title = DISTRACTOR_TITLES[d]
        if ev is None or ev.execution_record_id is None:
            missing.append(MissingItem(f"distractor:{d}",
                                       f"A query record ruling out {title}"))
        elif _blank(ev.note):
            missing.append(MissingItem(f"distractor:{d}",
                                       f"An interpretation note for {title}"))
    return missing


def evaluate_report(figure: int | None, cause: str | None, reconciliation: int,
                    root_cause_id: str = ROOT_CAUSE_ID) -> ReportEvaluation:
    """Exact-cents figure comparison and cause comparison; derives the stored outcome."""
    if (figure is None or isinstance(figure, bool) or not isinstance(figure, int)
            or cause is None):
        return ReportEvaluation("rejected_incomplete")
    fig = figure == reconciliation
    cse = cause == root_cause_id
    outcome = ("matched" if fig and cse else "figure_mismatch" if cse
               else "cause_mismatch" if fig else "both_mismatch")
    return ReportEvaluation(outcome, fig, cse)

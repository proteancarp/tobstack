"""Static curated Hint catalogue (Requirements 9.1, 9.2, 9.12, 9.13). No AI involved.

No Hint contains the Reconciliation, the Discrepancy, any corrected figure, or completed SQL
(Requirement 9.13). Tiers 1 and 2 do not state the root cause outright.

Tiers: 1 = nudge (reconsider, nothing specific); 2 = points to a table, relationship,
concept or SQL construct without the fix; 3 = near-explicit (likely problem plus a
diagnostic direction, still no completed solution).
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, IntEnum


class Phase(str, Enum):
    INVESTIGATION = "investigation"
    TRANSFER = "transfer"


class HintTier(IntEnum):
    NUDGE = 1
    DIRECTION = 2
    NEAR_EXPLICIT = 3


INVESTIGATION_STAGES = ("brief", "hypothesise", "investigate", "challenge", "report")
TRANSFER_STAGES = ("transfer",)
STAGES_BY_PHASE: dict[Phase, tuple[str, ...]] = {
    Phase.INVESTIGATION: INVESTIGATION_STAGES,
    Phase.TRANSFER: TRANSFER_STAGES,
}


@dataclass(frozen=True)
class Hint:
    hint_id: str
    phase: Phase
    stage: str
    tier: HintTier
    text: str


_RAW: dict[tuple[Phase, str], tuple[str, str, str]] = {
    (Phase.INVESTIGATION, "brief"): (
        "Before running anything, restate in your own words what exactly finance and the "
        "dashboard disagree about. Which part of the calculation could be wrong?",
        "Net sales has two parts. Look at the business rules in the brief and at the orders, "
        "order items and refunds tables, and think about which part could be miscounted.",
        "The disputed figure is built from a sales part and a refunds part. Plan to compute "
        "each part separately for the same set of eligible orders, so you can see which part "
        "differs from what you expect.",
    ),
    (Phase.INVESTIGATION, "hypothesise"): (
        "A good hypothesis can be proven wrong by a query. What result would make yours "
        "false?",
        "Pick one table or relationship your hypothesis depends on, for example how refunds "
        "relate to orders and to order items, and write down what you would expect to see there "
        "if you are right.",
        "Consider hypotheses about row counts per order. Ask whether any table could appear "
        "more than once per order after a join, and what that would do to a sum over it. "
        "Record a confidence that matches your evidence so far.",
    ),
    (Phase.INVESTIGATION, "investigate"): (
        "Which single query would best separate your hypothesis from its alternatives? "
        "Check what the audit feedback says about your last query.",
        "Compare the number of joined rows with the number of distinct orders and refunds. "
        "Think about whether grouping records at their natural level before combining tables "
        "could help you understand the difference.",
        "A likely culprit is a join that repeats records. Investigate whether the same refund "
        "appears more than once after joining refunds to order items. Compare the refund "
        "totals before and after the join, and identify which relationship changes the number "
        "of contributing rows.",
    ),
    (Phase.INVESTIGATION, "challenge"): (
        "Read the challenge as a question about your own evidence. What would you say to "
        "someone who disagrees with you?",
        "Go back to the queries linked to your hypothesis. Does each result really show what "
        "your note says it shows, and did the audit report anything on those queries?",
        "If you have ruled out a hypothesis, check that your evidence tests it directly. If "
        "you have not yet tested the alternatives such as statuses, missing discounts or "
        "orders without refunds, do that and revise your confidence.",
    ),
    (Phase.INVESTIGATION, "report"): (
        "A report must convince a sceptic. Is every claim tied to a query you ran?",
        "You need evidence for the cause you select and a separate piece of evidence for "
        "each alternative you ruled out. Check each of them against your query history.",
        "Revisit the grain of each measure in your investigation. Trace an order and its "
        "refunds through the joins you used, then check whether the records contributing to "
        "each aggregate still represent the business records you intended to count.",
    ),
    (Phase.TRANSFER, "transfer"): (
        "The task is similar to the case, but grouped differently. What changes when the "
        "result must be split by customer segment?",
        "Customers carry the segment. Think about how to reach it from orders, and keep the "
        "lessons from the case about joining refunds and items in mind.",
        "Compute sales and refunds in separate steps, each reduced to one row per order, "
        "then join them to customers and group by segment. Remember that missing discounts and "
        "orders without refunds must still be handled.",
    ),
}


def _build() -> dict[tuple[Phase, str, HintTier], Hint]:
    out: dict[tuple[Phase, str, HintTier], Hint] = {}
    for (phase, stage), texts in _RAW.items():
        for tier, text in zip(HintTier, texts):
            hid = f"{phase.value}.{stage}.t{int(tier)}"
            out[(phase, stage, tier)] = Hint(hid, phase, stage, tier, text)
    return out


HINT_CATALOGUE: dict[tuple[Phase, str, HintTier], Hint] = _build()


def get_hint(phase: Phase, stage: str, tier: HintTier) -> Hint:
    return HINT_CATALOGUE[(phase, stage, tier)]

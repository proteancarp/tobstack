"""Scripted Fallback_Challenges and the deterministic picker (Requirements 8.14 to 8.16, 8.20).

The picker uses the same inputs as the ProsecutorContext (the node's claim, Confidence and
linked Execution_Records with their stored audit results) plus the node's current
Hypothesis_Status derived from the Reasoning_Graph. It always returns a challenge.

Priority (first match wins):
1. falsified_not_revised     the node's current status is Falsified (a revision would make it
                             Revised, so Falsified means not yet revised)
2. audit_finding_unaddressed a linked Execution_Record carries a stored Audit_Finding
3. confidence_vs_evidence    no linked Execution_Record, or none of them returned a result
4. distractor_untested       the first Distractor (fixed order) that none of the linked query
                             texts appears to examine (keyword heuristic, documented below)
5. evidence_interpretation   generic question about alternative explanations of the evidence

Scripted text is a Socratic question or counter-evidence from the learner's own records. It
never contains digits other than an Audit_Rule id (e.g. R1), SQL, figures, the Reconciliation,
the Discrepancy or the Root_Cause. Placeholders are filled only with the learner's Confidence
value and a stored rule id.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

from app.prosecutor.context import ExecutionRef, ProsecutorContext


@dataclass(frozen=True)
class ScriptedChallenge:
    challenge_kind: str
    text: str
    refs: tuple[str, ...]   # opaque context refs (H1, E1, F1...)


def _has(text: str, *words: str) -> bool:
    return all(re.search(rf"\b{re.escape(w)}\b", text) for w in words)


# (id, plain-language description, "examined" probe over lower-cased linked query texts).
# The probe is a deliberately simple keyword heuristic: it only decides which Distractor the
# scripted question mentions, never correctness.
DISTRACTOR_PROBES: tuple[tuple[str, str, Callable[[str], bool]], ...] = (
    ("non_eligible_order_status",
     "orders whose status is not Completed",
     lambda t: _has(t, "orders", "status")),
    ("non_eligible_refund_status",
     "refunds whose status is not Completed",
     lambda t: _has(t, "refunds", "status")),
    ("null_discount",
     "order items with no discount recorded",
     lambda t: _has(t, "discount_minor_units")),
    ("refund_free_orders",
     "completed orders that have no refunds at all",
     lambda t: _has(t, "refunds") and (_has(t, "left") or _has(t, "not", "exists")
                                       or _has(t, "not", "in"))),
    ("single_item_multi_refund",
     "orders with a single item that received more than one refund",
     lambda t: _has(t, "refunds", "order_items", "count")),
)

TEMPLATES: dict[str, str] = {
    "falsified_not_revised": (
        "You marked this hypothesis Falsified based on the evidence you linked. What does that "
        "result rule out, and what revised claim would you test next?"),
    "audit_finding_unaddressed": (
        "The auditor reported rule {rule_id} on a query you linked to this hypothesis. How does "
        "that finding affect what you can conclude from its result?"),
    "confidence_no_evidence": (
        "You rated your confidence {confidence}, but this hypothesis has no linked query result "
        "yet. Which result from your own queries would justify that level of confidence?"),
    "confidence_no_result": (
        "You rated your confidence {confidence}, but none of the queries linked to this "
        "hypothesis returned a result. What evidence supports that level of confidence?"),
    "distractor_untested": (
        "Your linked queries do not seem to examine {distractor}. How have you ruled out that "
        "they explain the difference finance disputes, and which of your results shows it?"),
    "evidence_interpretation": (
        "What other explanation could produce the same results you linked, and what would you "
        "query to tell the two explanations apart?"),
}


def _exec_refs(execs: list[ExecutionRef]) -> tuple[str, ...]:
    return tuple(e.ref for e in execs)


def pick_fallback(context: ProsecutorContext, current_status: str | None) -> ScriptedChallenge:
    h = context.hypothesis.ref
    execs = context.executions

    if current_status == "Falsified":
        return ScriptedChallenge("falsified_not_revised", TEMPLATES["falsified_not_revised"],
                                 (h, *_exec_refs(execs)))

    for e in execs:
        if e.findings:
            f = e.findings[0]
            rule = f.rule_id if re.fullmatch(r"R[1-5]", f.rule_id) else "finding"
            text = TEMPLATES["audit_finding_unaddressed"].format(rule_id=rule)
            return ScriptedChallenge("audit_finding_unaddressed", text, (h, e.ref, f.ref))

    confidence = context.hypothesis.confidence.lower() or "unstated"
    if not execs:
        return ScriptedChallenge(
            "confidence_vs_evidence",
            TEMPLATES["confidence_no_evidence"].format(confidence=confidence), (h,))
    if not any(e.outcome == "success" for e in execs):
        return ScriptedChallenge(
            "confidence_vs_evidence",
            TEMPLATES["confidence_no_result"].format(confidence=confidence),
            (h, *_exec_refs(execs)))

    texts = [e.query_text.lower() for e in execs]
    for _id, description, probe in DISTRACTOR_PROBES:
        if not any(probe(t) for t in texts):
            return ScriptedChallenge(
                "distractor_untested",
                TEMPLATES["distractor_untested"].format(distractor=description),
                (h, *_exec_refs(execs)))

    return ScriptedChallenge("evidence_interpretation", TEMPLATES["evidence_interpretation"],
                             (h, *_exec_refs(execs)))

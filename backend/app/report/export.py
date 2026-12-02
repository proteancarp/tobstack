"""Plain-text export of a report (Requirement 10.11).

The Reconciliation and Discrepancy are included only when `result.revealed` is set, which the
service does only for a stored `matched` report.
"""
from __future__ import annotations

from app.report.models import CAUSE_LABELS, ReportResult


def _cents(v: int | None) -> str:
    return "not given" if v is None else f"{v} cents"


def render_text(result: ReportResult) -> str:
    r = result.report
    out = ["ROOT CAUSE REPORT", f"Submitted: {r.submitted_at.isoformat()}",
           f"Outcome: {r.outcome}", result.message, ""]
    out += ["Selected cause: " + (CAUSE_LABELS.get(r.selected_cause or "", r.selected_cause)
                                  or "not given"),
            "Explanation: " + (r.explanation or "not given"),
            "Corrected figure: " + _cents(r.corrected_figure_minor_units), ""]
    if result.missing_items:
        out += ["Missing items:"] + [f"  - {m.label}" for m in result.missing_items] + [""]
    out.append("Hypotheses:")
    out += [f"  - [{h.final_status}] {h.claim} (confidence {h.confidence}): {h.rationale}"
            for h in result.hypotheses] or ["  (none)"]
    out.append("")
    for title, role in (("Supporting evidence", "supporting"),
                        ("Distractor evidence", "distractor")):
        out.append(f"{title}:")
        for e in (x for x in result.evidence if x.role == role):
            out.append(f"  - {e.distractor_id + ': ' if e.distractor_id else ''}{e.note}")
            out.append(f"    Query: {e.query_text}")
            if e.columns is not None:
                out.append(f"    Columns: {', '.join(e.columns)}")
            for row in e.result_excerpt or []:
                out.append(f"    Row: {row}")
            out.append(f"    Audit: {e.audit_outcome}")
            for f in e.audit_findings:
                out.append(f"      {f.get('rule_id')}: {f.get('reason')}")
        out.append("")
    a = result.assistance
    out.append(f"Investigation assistance level: {a.investigation_level}")
    out += [f"  - tier {h['tier']} hint {h['hint_id']}" for h in a.investigation_hints]
    out.append("Transfer assistance level: "
               + ("Not attempted" if a.transfer_level == "Not_Attempted" else a.transfer_level))
    if a.transfer_level != "Not_Attempted":
        out += [f"  - tier {h['tier']} hint {h['hint_id']}" for h in a.transfer_hints]
    if result.revealed is not None:
        out += ["", f"Reconciliation: {result.revealed.reconciliation_minor_units} cents",
                f"Discrepancy: {result.revealed.discrepancy_minor_units} cents"]
    return "\n".join(out) + "\n"

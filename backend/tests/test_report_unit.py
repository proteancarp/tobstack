"""Unit tests for report completeness and comparison (task 16.1).

**Validates: Requirements 10.1, 10.2, 10.5, 10.6**
"""
import uuid

from app.report.evaluate import completeness, evaluate_report
from app.report.models import DISTRACTOR_IDS, ROOT_CAUSE_ID, EvidenceRef

R = uuid.uuid4()
FULL = {d: EvidenceRef(R, "ruled out") for d in DISTRACTOR_IDS}


def _c(**kw):
    base = dict(hypothesis_count=1, selected_cause=ROOT_CAUSE_ID, explanation="because",
                corrected_figure=100, supporting_record_ids=[R], distractor_evidence=FULL)
    base.update(kw)
    return [m.code for m in completeness(**base)]


def test_complete():
    assert _c() == []


def test_names_every_missing_item():
    codes = _c(hypothesis_count=0, selected_cause=None, explanation="  ", corrected_figure=None,
               supporting_record_ids=[], distractor_evidence={})
    assert codes == ["hypothesis", "selected_cause", "explanation", "supporting_evidence",
                     "corrected_figure"] + [f"distractor:{d}" for d in DISTRACTOR_IDS]


def test_underevidenced_distractor_missing_record_or_note():
    ev = dict(FULL)
    ev["null_discount"] = EvidenceRef(R, "")
    ev["refund_free_orders"] = EvidenceRef(None, "note")
    assert _c(distractor_evidence=ev) == ["distractor:null_discount",
                                          "distractor:refund_free_orders"]


def test_unknown_cause_and_bool_figure_are_missing():
    assert _c(selected_cause="bogus", corrected_figure=True) == ["selected_cause",
                                                                 "corrected_figure"]


def test_outcomes():
    e = evaluate_report
    assert e(500, ROOT_CAUSE_ID, 500).outcome == "matched"
    assert e(499, ROOT_CAUSE_ID, 500).outcome == "figure_mismatch"
    assert e(500, "null_discount", 500).outcome == "cause_mismatch"
    assert e(1, "null_discount", 500).outcome == "both_mismatch"
    assert e(None, ROOT_CAUSE_ID, 500).outcome == "rejected_incomplete"
    m = e(499, "null_discount", 500)
    assert (m.figure_matches, m.cause_matches) == (False, False)

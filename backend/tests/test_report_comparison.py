"""Pure report completeness and comparison tests (task 16.2).

**Validates: Requirements 10.1, 10.2, 10.5, 10.6, 10.10, 14.9**
"""
from __future__ import annotations

import uuid

import pytest

from app.report.evaluate import completeness, evaluate_report
from app.report.models import DISTRACTOR_IDS, ROOT_CAUSE_ID, EvidenceRef

RID = uuid.uuid4()
RECON = 1_234_567


def _full_distractors():
    return {d: EvidenceRef(RID, "ruled out") for d in DISTRACTOR_IDS}


def _missing(**over):
    kw = dict(hypothesis_count=1, selected_cause=ROOT_CAUSE_ID, explanation="why",
              corrected_figure=RECON, supporting_record_ids=[RID],
              distractor_evidence=_full_distractors())
    kw.update(over)
    return [m.code for m in completeness(**kw)]


def test_complete_report_has_no_missing_items():
    assert _missing() == []


@pytest.mark.parametrize("over,code", [
    ({"hypothesis_count": 0}, "hypothesis"),
    ({"selected_cause": None}, "selected_cause"),
    ({"selected_cause": "not_a_cause"}, "selected_cause"),
    ({"explanation": None}, "explanation"),
    ({"explanation": "   "}, "explanation"),
    ({"supporting_record_ids": []}, "supporting_evidence"),
    ({"supporting_record_ids": [None]}, "supporting_evidence"),
    ({"corrected_figure": None}, "corrected_figure"),
    ({"corrected_figure": 12.5}, "corrected_figure"),
    ({"corrected_figure": True}, "corrected_figure"),
])
def test_each_missing_item_is_named_individually(over, code):
    assert _missing(**over) == [code]


@pytest.mark.parametrize("d", DISTRACTOR_IDS)
def test_distractor_lacking_record_is_named(d):
    ev = _full_distractors()
    ev[d] = EvidenceRef(None, "has a note")
    assert _missing(distractor_evidence=ev) == [f"distractor:{d}"]
    del ev[d]
    assert _missing(distractor_evidence=ev) == [f"distractor:{d}"]


@pytest.mark.parametrize("d", DISTRACTOR_IDS)
@pytest.mark.parametrize("note", [None, "", "  \n"])
def test_distractor_lacking_note_is_named(d, note):
    ev = _full_distractors()
    ev[d] = EvidenceRef(RID, note)
    assert _missing(distractor_evidence=ev) == [f"distractor:{d}"]


def test_everything_missing_names_every_item():
    codes = _missing(hypothesis_count=0, selected_cause=None, explanation="",
                     supporting_record_ids=[], corrected_figure=None, distractor_evidence={})
    assert codes == ["hypothesis", "selected_cause", "explanation", "supporting_evidence",
                     "corrected_figure"] + [f"distractor:{d}" for d in DISTRACTOR_IDS]


def test_matched_requires_exact_cents():
    assert evaluate_report(RECON, ROOT_CAUSE_ID, RECON).outcome == "matched"


@pytest.mark.parametrize("delta", [-1, 1, -100, 100])
def test_off_by_small_amount_is_figure_mismatch(delta):
    e = evaluate_report(RECON + delta, ROOT_CAUSE_ID, RECON)
    assert (e.outcome, e.figure_matches, e.cause_matches) == ("figure_mismatch", False, True)


@pytest.mark.parametrize("d", DISTRACTOR_IDS)
def test_right_figure_distractor_cause_is_cause_mismatch(d):
    e = evaluate_report(RECON, d, RECON)
    assert (e.outcome, e.figure_matches, e.cause_matches) == ("cause_mismatch", True, False)


def test_both_wrong():
    e = evaluate_report(RECON + 1, DISTRACTOR_IDS[0], RECON)
    assert (e.outcome, e.figure_matches, e.cause_matches) == ("both_mismatch", False, False)


def test_missing_figure_or_cause_is_incomplete():
    assert evaluate_report(None, ROOT_CAUSE_ID, RECON).outcome == "rejected_incomplete"
    assert evaluate_report(RECON, None, RECON).outcome == "rejected_incomplete"
    assert evaluate_report(True, ROOT_CAUSE_ID, RECON).outcome == "rejected_incomplete"

"""Unit tests: hint catalogue guard and derive_level (task 13.1).

**Validates: Requirements 9.1, 9.2, 9.6, 9.7, 9.8, 9.9, 9.11, 9.13**
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import pytest

from app.assistance.catalogue import (
    HINT_CATALOGUE, STAGES_BY_PHASE, HintTier, Phase,
)
from app.assistance.levels import AssistanceLevel, derive_level
from app.assistance.service import choose_tier

SQL_PATTERNS = [
    re.compile(r"\bselect\b.*\bfrom\b", re.I | re.S),
    re.compile(r"\b(insert\s+into|update\s+\w+\s+set|delete\s+from|create\s+table)\b", re.I),
    re.compile(r"```|`"),
    re.compile(r";"),
]


def test_every_stage_has_tiers_1_to_3():
    assert STAGES_BY_PHASE[Phase.INVESTIGATION] == (
        "brief", "hypothesise", "investigate", "challenge", "report")
    assert STAGES_BY_PHASE[Phase.TRANSFER] == ("transfer",)
    for phase, stages in STAGES_BY_PHASE.items():
        for stage in stages:
            for tier in HintTier:
                assert (phase, stage, tier) in HINT_CATALOGUE
    assert len(HINT_CATALOGUE) == 18


@pytest.mark.parametrize("hint", list(HINT_CATALOGUE.values()), ids=lambda h: h.hint_id)
def test_entry_has_no_figures_sql_or_forbidden_words(hint):
    text = hint.text
    assert not re.search(r"\d", text), "digits could represent amounts"
    assert not re.search(r"[$€£]|\bcents?\b.*\bis\b", text)
    assert not re.search(r"reconciliation|discrepancy", text, re.I)
    for pat in SQL_PATTERNS:
        assert not pat.search(text), pat.pattern
    assert text.strip() and hint.hint_id == f"{hint.phase.value}.{hint.stage}.t{int(hint.tier)}"


@pytest.mark.parametrize("hint", [h for h in HINT_CATALOGUE.values() if h.tier <= 2],
                         ids=lambda h: h.hint_id)
def test_tier1_2_do_not_state_root_cause_outright(hint):
    assert not re.search(r"fan-?out|counted once per|repeats? (each )?refund", hint.text, re.I)


@dataclass
class R:
    phase: Phase
    tier: int


def test_unaided_light_heavy_boundaries():
    inv = Phase.INVESTIGATION
    assert derive_level([], inv, False) is AssistanceLevel.UNAIDED
    assert derive_level([R(inv, 2)] * 3, inv, False) is AssistanceLevel.LIGHT
    assert derive_level([R(inv, 1)] * 4, inv, False) is AssistanceLevel.HEAVY
    assert derive_level([R(inv, 3)], inv, False) is AssistanceLevel.HEAVY


def test_transfer_not_attempted_never_unaided():
    assert derive_level([], Phase.TRANSFER, False) is AssistanceLevel.NOT_ATTEMPTED
    assert derive_level([R(Phase.TRANSFER, 3)], Phase.TRANSFER, False) is AssistanceLevel.NOT_ATTEMPTED
    assert derive_level([], Phase.TRANSFER, True) is AssistanceLevel.UNAIDED


def test_phase_independence():
    recs = [R(Phase.TRANSFER, 3)] * 5
    assert derive_level(recs, Phase.INVESTIGATION, True) is AssistanceLevel.UNAIDED
    recs = [R(Phase.INVESTIGATION, 3)] * 5
    assert derive_level(recs, Phase.TRANSFER, True) is AssistanceLevel.UNAIDED
    assert derive_level(recs, Phase.TRANSFER, False) is AssistanceLevel.NOT_ATTEMPTED


def test_monotonic_as_hints_accumulate():
    order = [AssistanceLevel.UNAIDED, AssistanceLevel.LIGHT, AssistanceLevel.HEAVY]
    recs: list[R] = []
    last = 0
    for tier in (1, 2, 1, 1, 3, 1):
        recs.append(R(Phase.INVESTIGATION, tier))
        cur = order.index(derive_level(recs, Phase.INVESTIGATION, False))
        assert cur >= last
        last = cur


def test_choose_tier():
    assert choose_tier(set(), None) == 1
    assert choose_tier({1}, None) == 2
    assert choose_tier(set(), 3) == 3
    assert choose_tier({1, 3}, 3) == 2        # requested already revealed: lowest unrevealed
    assert choose_tier({1}, 1) == 2
    assert choose_tier({1, 2, 3}, None) is None

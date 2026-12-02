"""Unit tests for pure reasoning rules. **Validates: Requirements 6.1, 6.3, 6.9**"""
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.reasoning.models import (
    EvidenceRequiredError, ReasoningEdge, ReasoningNode, ValidationError,
    derive_current_status, validate_hypothesis_input, validate_status_change,
)


def test_hypothesis_requires_all_fields():
    assert validate_hypothesis_input(" a ", "b", "High") == ("a", "b", "High")
    for args in [("", "b", "Low"), ("a", "  ", "Low"), ("a", "b", None), ("a", "b", "Max")]:
        with pytest.raises(ValidationError):
            validate_hypothesis_input(*args)


def test_status_needs_evidence_and_interpretation():
    with pytest.raises(EvidenceRequiredError, match="Evidence is required"):
        validate_status_change("Supported", 0, "because")
    with pytest.raises(ValidationError):
        validate_status_change("Falsified", 1, " ")
    with pytest.raises(ValidationError):
        validate_status_change("Open", 1, "x")
    assert validate_status_change("Falsified", 1, " ok ") == "ok"


def _n(t, status):
    return ReasoningNode(uuid4(), uuid4(), t, None, None, None, status, datetime.now(timezone.utc))


def test_status_is_latest_appended():
    h, s, rev = _n("hypothesis", "Open"), _n("status_change", "Falsified"), _n("revision", "Open")
    edges = [ReasoningEdge(uuid4(), h.id, s.id, "falsified_by")]
    assert derive_current_status(h.id, [h], []) == "Open"
    assert derive_current_status(h.id, [h, s], edges) == "Falsified"
    edges.append(ReasoningEdge(uuid4(), rev.id, h.id, "revised_from"))
    assert derive_current_status(h.id, [h, s, rev], edges) == "Revised"
    assert derive_current_status(rev.id, [h, s, rev], edges) == "Open"

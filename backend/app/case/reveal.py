"""In-process cache of the Reconciliation and Discrepancy, with reveal gating.

The figures are loaded once at startup (see app.case.check). The only way to read
them is `reveal_figures(proof)`, which needs a `MatchedReportProof`. A proof can
only be built through `MatchedReportProof.from_matched_report`, which the report
service (task 16.1) must call after reading a stored `report_submissions` row whose
outcome is `matched` for the requesting session. Python cannot make this
unforgeable; the private token and the single factory keep accidental misuse out,
and a grep for `from_matched_report` shows every reveal path.

Nothing here is ever passed to the AI adapter.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from uuid import UUID

_TOKEN = object()


@dataclass(frozen=True)
class RevealedFigures:
    reconciliation_minor_units: int
    discrepancy_minor_units: int


class MatchedReportProof:
    __slots__ = ("report_submission_id", "session_id")

    def __init__(self, *, _token: object, session_id: UUID, report_submission_id: UUID) -> None:
        if _token is not _TOKEN:
            raise TypeError("MatchedReportProof must be built with from_matched_report()")
        object.__setattr__(self, "session_id", session_id)
        object.__setattr__(self, "report_submission_id", report_submission_id)

    def __setattr__(self, name, value):  # immutable
        raise AttributeError("MatchedReportProof is immutable")

    @classmethod
    def from_matched_report(cls, *, session_id: UUID, report_submission_id: UUID,
                            outcome: str) -> MatchedReportProof:
        """Placeholder factory for the report service: pass the stored row's outcome."""
        if outcome != "matched":
            raise PermissionError("figures are revealed only for a matched report")
        return cls(_token=_TOKEN, session_id=session_id, report_submission_id=report_submission_id)


class FiguresNotLoadedError(RuntimeError):
    pass


_lock = threading.Lock()
_figures: RevealedFigures | None = None


def load_figures(figures: RevealedFigures) -> None:
    """Called only by the startup check after all invariants pass."""
    global _figures
    with _lock:
        _figures = figures


def clear_figures() -> None:
    global _figures
    with _lock:
        _figures = None


def figures_loaded() -> bool:
    return _figures is not None


def reveal_figures(proof: MatchedReportProof) -> RevealedFigures:
    if not isinstance(proof, MatchedReportProof):
        raise PermissionError("a MatchedReportProof is required")
    fig = _figures
    if fig is None:
        raise FiguresNotLoadedError("case figures have not been computed")
    return fig


def forbidden_figures() -> frozenset[int]:
    """INTERNAL: the Reconciliation and Discrepancy as a frozenset of ints, solely so the
    Prosecutor's output validator can reject AI text that contains them (design.md, layered
    AI output safety, defence in depth).

    Never use this for display, never serialise it into a response, never send it to an
    adapter. It is deliberately separate from `reveal_figures`, which stays gated by a
    MatchedReportProof. Returns an empty set when the cache is not loaded.
    """
    fig = _figures
    if fig is None:
        return frozenset()
    return frozenset({fig.reconciliation_minor_units, fig.discrepancy_minor_units})


_segment_reference: dict[str, int] | None = None


def load_segment_reference(per_segment: dict[str, int]) -> None:
    """Called only by the startup check, from the Reference_Computation result."""
    global _segment_reference
    with _lock:
        _segment_reference = {str(k): int(v) for k, v in per_segment.items()}


def clear_segment_reference() -> None:
    global _segment_reference
    with _lock:
        _segment_reference = None


def segment_reference_for_comparison() -> dict[str, int] | None:
    """INTERNAL: the Transfer_Challenge reference result (per-segment net revenue in Minor_Units),
    solely for the transfer service's exact comparison (Requirement 11.6, 11.9). Same trust level
    as `forbidden_figures`: never display it, serialise it, log it, or send it to an adapter.
    Returns a copy, or None when the cache is not loaded (the caller must fail closed).
    """
    ref = _segment_reference
    return None if ref is None else dict(ref)


def reconciliation_for_comparison() -> int | None:
    """INTERNAL: the Reconciliation, solely for the report service's exact-cents comparison
    (Requirement 10.5). Same trust level as `forbidden_figures`: never display it, never put
    it in a response or export, never send it to an adapter. `reveal_figures` stays gated by a
    MatchedReportProof; figures reach the learner only through that path. Returns None when
    the cache is not loaded (the caller must fail closed, not treat None as a match).
    """
    fig = _figures
    return None if fig is None else fig.reconciliation_minor_units

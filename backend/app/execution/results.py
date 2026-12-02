"""Pure row-cap logic for learner query results (Requirements 4.7, 4.8)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

ROW_CAP = 500


@dataclass(frozen=True)
class RowCapResult:
    rows: list[Any]
    row_count_returned: int
    truncated: bool
    # Exact when not truncated; None (unknown) when truncated. Never fabricated.
    total_row_count: int | None


def apply_row_cap(rows: Sequence[Any], limit: int = ROW_CAP) -> RowCapResult:
    """Cap fetched rows at ``limit``.

    The executor fetches at most ``limit + 1`` rows. If more than ``limit``
    arrive, the first ``limit`` are kept, ``truncated`` is set and the total
    is reported as unknown.
    """
    if limit < 0:
        raise ValueError("limit must be non-negative")
    n = len(rows)
    if n > limit:
        return RowCapResult(list(rows[:limit]), limit, True, None)
    return RowCapResult(list(rows), n, False, n)

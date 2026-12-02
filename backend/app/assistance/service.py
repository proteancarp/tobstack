"""Assistance / Hint service (Requirements 9.1 to 9.13).

Hints are appended as Assistance_Records only. Challenges from the Prosecutor are never
Hints and never pass through this module (Requirement 8.21).
"""
from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from psycopg_pool import AsyncConnectionPool

from app.assistance.catalogue import STAGES_BY_PHASE, Hint, HintTier, Phase, get_hint
from app.assistance.levels import AssistanceLevel, derive_level
from app.assistance.repository import AssistanceRecord, AssistanceRepository


class HintError(Exception):
    """Learner-safe error with a fixed message."""


class InvalidHintRequest(HintError):
    pass


class TransferNotStarted(HintError):
    def __init__(self) -> None:
        super().__init__("Transfer hints are available only after you open the Transfer "
                         "challenge.")


NO_MORE_HINTS_MESSAGE = "There are no more hints for this stage."


@dataclass(frozen=True)
class HintResult:
    hint: Hint | None          # None when no more hints
    no_more_hints: bool
    message: str | None = None


@dataclass(frozen=True)
class AssistanceLevels:
    investigation: AssistanceLevel
    transfer: AssistanceLevel
    investigation_records: list[AssistanceRecord]
    transfer_records: list[AssistanceRecord]


def choose_tier(revealed: set[int], requested_tier: int | None) -> int | None:
    """Lowest unrevealed tier, or the requested higher unrevealed tier; None if exhausted."""
    remaining = [t for t in (1, 2, 3) if t not in revealed]
    if not remaining:
        return None
    lowest = remaining[0]
    if requested_tier is not None and requested_tier > lowest and requested_tier in remaining:
        return requested_tier
    return lowest


class AssistanceService:
    def __init__(self, app_pool: AsyncConnectionPool) -> None:
        self._pool = app_pool

    async def request_hint(self, session_id: UUID, phase: Phase, stage: str,
                           requested_tier: int | None = None) -> HintResult:
        if stage not in STAGES_BY_PHASE.get(phase, ()):
            raise InvalidHintRequest("Unknown stage for this phase.")
        if requested_tier is not None and requested_tier not in (1, 2, 3):
            raise InvalidHintRequest("Hint tier must be 1, 2 or 3.")
        async with self._pool.connection() as conn:
            async with conn.transaction():
                repo = AssistanceRepository(conn, session_id)
                await repo.lock()
                if phase is Phase.TRANSFER and not await repo.transfer_started():
                    raise TransferNotStarted()
                records = await repo.list_records(phase)
                revealed = {r.tier for r in records if r.stage == stage}
                tier = choose_tier(revealed, requested_tier)
                if tier is None:
                    return HintResult(None, True, NO_MORE_HINTS_MESSAGE)
                hint = get_hint(phase, stage, HintTier(tier))
                await repo.append(phase, stage, tier, hint.hint_id)
                return HintResult(hint, False)

    async def get_levels(self, session_id: UUID) -> AssistanceLevels:
        async with self._pool.connection() as conn:
            repo = AssistanceRepository(conn, session_id)
            records = await repo.list_records()
            started = await repo.transfer_started()
        inv = [r for r in records if r.phase is Phase.INVESTIGATION]
        tr = [r for r in records if r.phase is Phase.TRANSFER]
        return AssistanceLevels(
            investigation=derive_level(records, Phase.INVESTIGATION, started),
            transfer=derive_level(records, Phase.TRANSFER, started),
            investigation_records=inv,
            transfer_records=tr if started else [],
        )

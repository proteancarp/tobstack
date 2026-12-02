"""Pure Assistance_Level derivation (Requirements 9.6 to 9.11). No numeric score."""
from __future__ import annotations

from enum import Enum
from typing import Protocol, Sequence

from app.assistance.catalogue import Phase


class AssistanceLevel(str, Enum):
    NOT_ATTEMPTED = "Not_Attempted"
    UNAIDED = "Unaided"
    LIGHT = "Light"
    HEAVY = "Heavy"


class _Record(Protocol):
    phase: Phase | str
    tier: int


def derive_level(records: Sequence[_Record], phase: Phase, transfer_started: bool) -> AssistanceLevel:
    """Level for one phase from that phase's own records only.

    Transfer is Not_Attempted exactly when the session has no transfer_starts row.
    Unaided: no hints. Light: at most 3 hints and none above tier 2. Heavy otherwise.
    """
    if phase is Phase.TRANSFER and not transfer_started:
        return AssistanceLevel.NOT_ATTEMPTED
    mine = [r for r in records if Phase(r.phase) is phase]
    if not mine:
        return AssistanceLevel.UNAIDED
    if len(mine) <= 3 and max(int(r.tier) for r in mine) <= 2:
        return AssistanceLevel.LIGHT
    return AssistanceLevel.HEAVY

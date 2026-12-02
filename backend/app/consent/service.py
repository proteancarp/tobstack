"""Consent Service (design.md; Requirements 8.2, 8.4 to 8.7, 8.18).

AI_Consent is per session and append-only: grant, decline and withdraw each append one
consent_events row; the current state is the latest event. With no events the state is
`not_given`, which means nothing may be sent to an AI provider.

Decisions:
- `withdraw` is accepted in any state and always recorded (it is an explicit learner choice
  and the history is preserved). It is only meaningful after a grant; otherwise the state
  becomes `withdrawn`, which equally permits nothing.
- A later `grant` after decline or withdraw is allowed (the latest event wins).
- This module touches only consent_events. Declining or withdrawing never reads or writes
  assistance records, hints or any other feature state (8.18).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.consent.repository import ConsentRepository

NOT_GIVEN = "not_given"
GRANTED = "granted"
DECLINED = "declined"
WITHDRAWN = "withdrawn"

# Public action name -> stored decision (and resulting state).
_ACTIONS = {"grant": GRANTED, "decline": DECLINED, "withdraw": WITHDRAWN}


class InvalidConsentDecision(ValueError):
    pass


@dataclass(frozen=True)
class ConsentState:
    state: str  # not_given | granted | declined | withdrawn

    @property
    def granted(self) -> bool:
        return self.state == GRANTED


def state_from_decision(decision: str | None) -> ConsentState:
    return ConsentState(decision if decision else NOT_GIVEN)


def ai_permitted(state: ConsentState, settings) -> bool:
    """True only when consent is currently granted AND the feature flag is on."""
    return state.granted and bool(settings.ai_prosecutor_enabled)


class ConsentService:
    def __init__(self, pool) -> None:
        self._pool = pool

    async def current_state(self, session_id: UUID) -> ConsentState:
        async with self._pool.connection() as conn:
            return state_from_decision(await ConsentRepository(conn, session_id).latest_decision())

    async def record(self, session_id: UUID, decision: str) -> ConsentState:
        """decision is one of 'grant', 'decline', 'withdraw'. Appends one event."""
        stored = _ACTIONS.get(decision)
        if stored is None:
            raise InvalidConsentDecision("Choose grant, decline or withdraw.")
        async with self._pool.connection() as conn, conn.transaction():
            await ConsentRepository(conn, session_id).insert_event(stored)
        return ConsentState(stored)

    async def history(self, session_id: UUID) -> list[dict]:
        async with self._pool.connection() as conn:
            return await ConsentRepository(conn, session_id).list_events()

    async def is_ai_permitted(self, session_id: UUID, settings) -> bool:
        return ai_permitted(await self.current_state(session_id), settings)

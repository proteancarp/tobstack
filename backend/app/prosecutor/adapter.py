"""Provider-neutral AI adapter protocol (design.md, Prosecutor). No real provider exists."""
from __future__ import annotations

from typing import Any, Protocol

from app.config import Settings
from app.prosecutor.context import ProsecutorContext


class AdapterError(Exception):
    """Provider unavailable or failed. 14.3 maps this to a scripted fallback."""


class AIAdapter(Protocol):
    async def generate(self, context: ProsecutorContext, timeout_s: float) -> str | dict[str, Any]:
        """Return the provider's raw output (JSON text or dict). Unvalidated; 14.3 validates it."""
        ...


def get_adapter(settings: Settings) -> AIAdapter | None:
    """None when AI_PROSECUTOR_ENABLED is off (default). No provider is selected yet
    (Requirement 8.19), so None is also returned when it is on."""
    if not settings.ai_prosecutor_enabled:
        return None
    return None

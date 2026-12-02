"""Fake adapter for tests: scripted responses, delays, errors, and a call spy."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

from app.prosecutor.adapter import AdapterError
from app.prosecutor.context import ProsecutorContext


@dataclass(frozen=True)
class FakeCall:
    context: ProsecutorContext
    timeout_s: float


class FakeAdapter:
    """Responses are consumed in order; the last one repeats. An Exception instance in the
    script is raised. `delay_s` sleeps before answering (use with asyncio.wait_for in tests)."""

    def __init__(self, responses: list[str | dict[str, Any] | Exception] | None = None,
                 delay_s: float = 0.0) -> None:
        self._responses = list(responses) if responses else [AdapterError("no script")]
        self._delay_s = delay_s
        self.calls: list[FakeCall] = []

    @property
    def call_count(self) -> int:
        return len(self.calls)

    async def generate(self, context: ProsecutorContext, timeout_s: float) -> str | dict[str, Any]:
        self.calls.append(FakeCall(context, timeout_s))
        if self._delay_s:
            await asyncio.sleep(self._delay_s)
        idx = min(len(self.calls) - 1, len(self._responses) - 1)
        item = self._responses[idx]
        if isinstance(item, Exception):
            raise item
        return item

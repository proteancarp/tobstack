"""Base for session-scoped repositories (design.md, Session isolation).

Every repository takes a required session_id and resolves rows by (session_id, id).
A row owned by another session and a row that does not exist are indistinguishable:
both yield NotFoundError, which maps to one fixed 404 body.
"""
from __future__ import annotations

from typing import TypeVar
from uuid import UUID

T = TypeVar("T")

NOT_FOUND_STATUS = 404
NOT_FOUND_BODY = {"detail": "Not found."}


class NotFoundError(Exception):
    """Raised for non-owned and nonexistent ids alike."""


class SessionScopedRepository:
    def __init__(self, session_id: UUID) -> None:
        if not isinstance(session_id, UUID):
            raise TypeError("session_id (UUID) is required")
        self.session_id = session_id

    @staticmethod
    def require(row: T | None) -> T:
        """Return the row or raise NotFoundError (use on session-scoped lookups)."""
        if row is None:
            raise NotFoundError
        return row

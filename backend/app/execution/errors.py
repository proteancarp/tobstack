"""Learner-safe database error sanitisation (Requirements 4.6, 4.9, 4.10).

Only SQLSTATE, the primary message and the detail are ever forwarded. CONTEXT,
HINT, position/internal query, schema/table internals, hostnames, file paths
and stack traces are never included.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

TIMEOUT_SQLSTATE = "57014"

_FIXED_MESSAGES: dict[str, str] = {
    "57014": "The query took longer than 5 seconds and was stopped. No partial "
    "result is shown. Simplify the query or filter earlier, then run it again.",
    "42501": "The query tried to use something you do not have permission to "
    "access. Only SELECT on the four Case tables is allowed.",
    "25006": "The query tried to change data, but the lab is read-only. "
    "Use a SELECT query instead.",
}

# SQLSTATEs whose primary message is shown (after the safety check).
_PRIMARY_MESSAGE_STATES = {"42P01", "42703", "42601", "42883", "42804", "22012", "42702", "42803"}

_GENERIC_MESSAGE = "The database could not run this query. Check the query and try again."
_UNSAFE_PLACEHOLDER = "The database reported an error. Check the query and try again."

_UNSAFE_PATTERNS = [
    re.compile(r"(?:^|[\s'\"(=])/[\w.\-]+(?:/[\w.\-]+)+"),  # unix path
    re.compile(r"\b[A-Za-z]:\\"),  # windows path
    re.compile(r"\bhost(?:name)?\b", re.I),
    re.compile(r"\bserver\b.*\bport\b", re.I),
    re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b"),  # IPv4
    re.compile(r"\b[\w\-]+(?:\.[\w\-]+)*\.(?:com|net|org|io|internal|local|lan)\b", re.I),
    re.compile(r"\bTraceback\b"),
    re.compile(r"\bFile \"", re.I),
    re.compile(r"\.(?:py|c|h|so|conf|sql):\d+"),
    re.compile(r"\bat line \d+ of\b", re.I),
    re.compile(r"\bCONTEXT:", re.I),
    re.compile(r"\bpassword\b", re.I),
    re.compile(r"\blab_(?:app|migrator|learner_ro|reference_ro|maintenance)\b"),
]


@dataclass(frozen=True)
class LearnerError:
    sqlstate: str | None
    message: str
    detail: str | None = None
    is_timeout: bool = False


def _is_unsafe(text: str) -> bool:
    return any(p.search(text) for p in _UNSAFE_PATTERNS)


def _clean(text: str | None) -> str | None:
    if not text:
        return None
    text = " ".join(text.split())
    if _is_unsafe(text):
        return None
    return text[:500]


def sanitize_db_error(
    exc: BaseException | None = None,
    *,
    sqlstate: str | None = None,
    primary: str | None = None,
    detail: str | None = None,
) -> LearnerError:
    """Map a database error to learner-safe text.

    Accepts a psycopg exception (reads only ``sqlstate`` and the ``diag``
    primary message and detail) or explicit diag fields.
    """
    if exc is not None:
        diag: Any = getattr(exc, "diag", None)
        sqlstate = sqlstate or getattr(exc, "sqlstate", None) or getattr(diag, "sqlstate", None)
        primary = primary or getattr(diag, "message_primary", None)
        detail = detail or getattr(diag, "message_detail", None)

    if sqlstate in _FIXED_MESSAGES:
        return LearnerError(
            sqlstate, _FIXED_MESSAGES[sqlstate], None, is_timeout=(sqlstate == TIMEOUT_SQLSTATE)
        )

    if sqlstate in _PRIMARY_MESSAGE_STATES:
        safe_primary = _clean(primary)
        if safe_primary is None:
            return LearnerError(sqlstate, _UNSAFE_PLACEHOLDER, None)
        return LearnerError(sqlstate, safe_primary, _clean(detail))

    return LearnerError(sqlstate, _GENERIC_MESSAGE, None)

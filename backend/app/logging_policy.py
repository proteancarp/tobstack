"""Logging policy (Requirements 14.12, 4.10, 12.2, 12.4).

* ``log_event`` is the single structured entry point. It accepts only
  ``{session_ref, outcome, duration_ms, sqlstate?}``; there is no free-text field, so
  query text cannot be passed to it.
* ``session_ref`` is a truncated SHA-256 of the internal session id, never the id.
* ``install_logging_policy`` installs a log-record factory that redacts cookies,
  session tokens, database URLs/passwords, raw UUIDs and long hex tokens from every
  record, and suppresses any record that contains both query text and a session
  identifier. A matching ``logging.Filter`` is provided for handlers.
"""
from __future__ import annotations

import hashlib
import logging
import re
from uuid import UUID

SUPPRESSED = "[log entry suppressed by policy]"

_COOKIE = re.compile(r"(?i)\b(set-cookie|cookie)\b(\s*[:=]\s*)[^\r\n]*")
_TOKEN = re.compile(r"(?i)((?:__Host-)?tobstack_session)(\s*[=:]\s*)[^\s;,'\"]+")
_PG_URL = re.compile(r"(?i)\bpostgres(?:ql)?(?:\+\w+)?://\S+")
_PASSWORD = re.compile(r"(?i)\b(password|passwd|pwd)(\s*[=:]\s*)[^\s;,'\"]+")
_UUID = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
_LONG_HEX = re.compile(r"\b[0-9a-fA-F]{32,}\b")

_SQL_LIKE = re.compile(
    r"(?is)\bselect\b.*\bfrom\b|\binsert\s+into\b|\bdelete\s+from\b|\bupdate\s+\w+\s+set\b"
    r"|\bwith\s+\w+\s+as\s*\(|\bdrop\s+table\b|\bcreate\s+table\b")
_SESSION_ID = re.compile(r"(?i)session_ref\s*=|session[_ ]?id|\bsession\b.*" + _UUID.pattern
                         + "|" + _UUID.pattern)


def session_ref(session_id: UUID) -> str:
    """Truncated hash of the internal session id, safe to log."""
    return hashlib.sha256(session_id.bytes).hexdigest()[:12]


def redact(text: str) -> str:
    text = _COOKIE.sub(r"\1\2[redacted]", text)
    text = _TOKEN.sub(r"\1\2[redacted]", text)
    text = _PG_URL.sub("postgresql://[redacted]", text)
    text = _PASSWORD.sub(r"\1\2[redacted]", text)
    text = _UUID.sub("[id-redacted]", text)
    return _LONG_HEX.sub("[token-redacted]", text)


def violates_policy(text: str) -> bool:
    """True when the text holds query text together with a session identifier."""
    return bool(_SQL_LIKE.search(text) and _SESSION_ID.search(text))


def sanitize(text: str) -> str:
    return SUPPRESSED if violates_policy(text) else redact(text)


class PolicyFilter(logging.Filter):
    """Handler filter: drops violating records and redacts the rest."""

    def filter(self, record: logging.LogRecord) -> bool:
        _apply(record)
        return record.getMessage() != SUPPRESSED


def _apply(record: logging.LogRecord) -> None:
    try:
        message = record.getMessage()
    except Exception:  # malformed format args must not break logging
        message = str(record.msg)
    clean = sanitize(message)
    if clean != message or record.args:
        record.msg = clean
        record.args = None
    if clean == SUPPRESSED:
        record.exc_info = None
        record.exc_text = None
    elif record.exc_info:
        # Keep only the exception type; messages and tracebacks may hold secrets.
        record.exc_text = f"{record.exc_info[0].__name__}" if record.exc_info[0] else None
        record.exc_info = None
    elif record.exc_text:
        record.exc_text = redact(record.exc_text)


_installed = False
_original_factory = logging.getLogRecordFactory()


def install_logging_policy() -> None:
    """Idempotently install the redacting record factory."""
    global _installed
    if _installed:
        return

    def factory(*args, **kwargs):
        record = _original_factory(*args, **kwargs)
        _apply(record)
        return record

    logging.setLogRecordFactory(factory)
    _installed = True


def log_event(
    event: str,
    *,
    session_ref: str | None,
    outcome: str,
    duration_ms: int,
    sqlstate: str | None = None,
    logger: logging.Logger | None = None,
) -> None:
    """Emit one structured entry: event, session_ref, outcome, duration_ms[, sqlstate]."""
    parts = f"{event} session_ref={session_ref or '-'} outcome={outcome} " \
            f"duration_ms={int(duration_ms)}"
    if sqlstate:
        parts += f" sqlstate={sqlstate}"
    (logger or logging.getLogger("tobstack.events")).info("%s", parts)

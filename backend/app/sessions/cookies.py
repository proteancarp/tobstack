"""Session token and cookie handling (design.md, Session Management and Security).

Token: 32 random bytes (256 bits), base64url without padding. Only SHA-256(token_bytes)
is stored (app.sessions.token_hash); the plaintext exists only in the cookie.

Cookie:
  production/test: name `__Host-tobstack_session`; HttpOnly, Secure, SameSite=Lax, Path=/,
                   no Domain, Max-Age 30 days (sliding).
  dev (APP_ENV=dev only): name `tobstack_session`, not Secure. The `__Host-` prefix requires
                   Secure, and browsers reject a prefixed cookie without it, so dev (plain
                   http://localhost) must use an unprefixed name. Every other attribute is kept.
Any non-dev environment with a non-Secure cookie is refused (CookieConfigError).
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import secrets
from dataclasses import dataclass

TOKEN_BYTES = 32
SESSION_MAX_AGE_S = 30 * 24 * 3600
PROD_COOKIE_NAME = "__Host-tobstack_session"
DEV_COOKIE_NAME = "tobstack_session"


class CookieConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class CookieSpec:
    name: str
    secure: bool
    httponly: bool = True
    samesite: str = "lax"
    path: str = "/"
    max_age: int = SESSION_MAX_AGE_S


def cookie_spec(app_env: str) -> CookieSpec:
    """Cookie attributes for the environment; raises if a non-dev spec would be non-Secure."""
    spec = (CookieSpec(name=DEV_COOKIE_NAME, secure=False) if app_env == "dev"
            else CookieSpec(name=PROD_COOKIE_NAME, secure=True))
    if app_env != "dev" and not spec.secure:
        raise CookieConfigError("a non-Secure session cookie is only allowed under APP_ENV=dev")
    if spec.name.startswith("__Host-") and not (spec.secure and spec.path == "/"):
        raise CookieConfigError("__Host- cookies must be Secure with Path=/")
    return spec


def generate_token() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(TOKEN_BYTES)).rstrip(b"=").decode("ascii")


def decode_token(token: str | None) -> bytes | None:
    """Raw 32 token bytes, or None for anything malformed (treated as an invalid token)."""
    if not token or len(token) != 43:
        return None
    try:
        raw = base64.urlsafe_b64decode(token + "=")
    except (binascii.Error, ValueError):
        return None
    return raw if len(raw) == TOKEN_BYTES else None


def hash_token(token: str) -> bytes | None:
    """SHA-256 of the token bytes, or None if the token is malformed."""
    raw = decode_token(token)
    return hashlib.sha256(raw).digest() if raw is not None else None


def set_session_cookie(response, spec: CookieSpec, token: str) -> None:
    """Set/refresh the cookie (30-day Max-Age from now)."""
    response.set_cookie(
        spec.name, token, max_age=spec.max_age, path=spec.path, secure=spec.secure,
        httponly=spec.httponly, samesite=spec.samesite,
    )

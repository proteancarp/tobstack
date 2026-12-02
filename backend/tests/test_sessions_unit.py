"""Unit tests for session tokens, cookie attributes and the scoped-repository base (task 8.1)."""
import base64
import hashlib
from uuid import uuid4

import pytest
from app.sessions.cookies import (
    SESSION_MAX_AGE_S,
    cookie_spec,
    decode_token,
    generate_token,
    hash_token,
    set_session_cookie,
)
from app.sessions.repository_base import NotFoundError, SessionScopedRepository
from fastapi import Response


def test_token_is_256_bit_unique_and_hash_is_sha256():
    t1, t2 = generate_token(), generate_token()
    assert t1 != t2
    raw = decode_token(t1)
    assert raw is not None and len(raw) == 32
    assert hash_token(t1) == hashlib.sha256(raw).digest()
    assert len(hash_token(t1)) == 32


@pytest.mark.parametrize("bad", [None, "", "short", "!" * 43, "A" * 44,
                                 base64.urlsafe_b64encode(b"x" * 31).decode()])
def test_malformed_tokens_are_invalid(bad):
    assert decode_token(bad) is None
    assert hash_token(bad) is None


@pytest.mark.parametrize("env", ["production", "test"])
def test_non_dev_cookie_is_host_prefixed_and_secure(env):
    spec = cookie_spec(env)
    assert spec.name == "__Host-tobstack_session"
    assert spec.secure and spec.httponly and spec.samesite == "lax" and spec.path == "/"
    assert spec.max_age == SESSION_MAX_AGE_S == 30 * 86400


def test_dev_cookie_is_unprefixed_and_not_secure():
    spec = cookie_spec("dev")
    assert spec.name == "tobstack_session" and not spec.secure and spec.httponly


def test_set_cookie_header_attributes():
    r = Response()
    set_session_cookie(r, cookie_spec("production"), generate_token())
    h = r.headers["set-cookie"]
    assert h.startswith("__Host-tobstack_session=")
    for part in ("HttpOnly", "Secure", "SameSite=lax", "Path=/", f"Max-Age={SESSION_MAX_AGE_S}"):
        assert part in h
    assert "Domain" not in h


def test_scoped_repository_requires_uuid_and_require_raises_not_found():
    with pytest.raises(TypeError):
        SessionScopedRepository("nope")  # type: ignore[arg-type]
    repo = SessionScopedRepository(uuid4())
    assert repo.require(5) == 5
    with pytest.raises(NotFoundError):
        repo.require(None)

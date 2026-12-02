import pytest
from pydantic import ValidationError

from app.config import TRANSPORT_BODY_CAP_BYTES, Settings

BASE = {
    "DB_URL_APP": "postgresql://a:s3cret@h/db",
    "DB_URL_LEARNER_RO": "postgresql://l:s3cret@h/db",
    "DB_URL_REFERENCE_RO": "postgresql://r:s3cret@h/db",
}


def make(monkeypatch, **extra):
    for k in ("DB_URL_MIGRATOR", "DB_URL_MAINTENANCE", "APP_ENV", "ALLOWED_ORIGINS",
              "AI_PROSECUTOR_ENABLED", "MAX_QUERY_CHARS"):
        monkeypatch.delenv(k, raising=False)
    for k, v in {**BASE, **extra}.items():
        monkeypatch.setenv(k, v)
    return Settings()


def test_defaults_and_no_migrator_required(monkeypatch):
    s = make(monkeypatch)
    assert s.ai_prosecutor_enabled is False
    assert s.max_query_chars == 20_000
    assert s.transport_body_cap_bytes == TRANSPORT_BODY_CAP_BYTES == 100_000
    assert s.db_url_migrator is None


def test_origins_parsed(monkeypatch):
    s = make(monkeypatch, ALLOWED_ORIGINS="http://a.test, http://b.test")
    assert s.allowed_origins == ["http://a.test", "http://b.test"]


def test_secrets_not_in_repr(monkeypatch):
    assert "s3cret" not in repr(make(monkeypatch))


def test_missing_required_url_fails(monkeypatch):
    monkeypatch.delenv("DB_URL_APP", raising=False)
    monkeypatch.setenv("DB_URL_LEARNER_RO", "x")
    monkeypatch.setenv("DB_URL_REFERENCE_RO", "x")
    with pytest.raises(ValidationError):
        Settings()

"""Smoke tests for the transport cap, CSRF/Origin checks and generic error handlers (task 8.2)."""
import psycopg
import pytest
from app.config import Settings
from app.main import create_app
from fastapi import Request
from fastapi.testclient import TestClient

ORIGIN = "https://lab.example"
GOOD = {"Origin": ORIGIN, "X-Tobstack-CSRF": "1", "Content-Type": "application/json"}


def _settings(**kw) -> Settings:
    return Settings(app_env="test", allowed_origins=[ORIGIN], db_url_app="postgresql://x/x",
                    db_url_learner_ro="postgresql://x/x",
                    db_url_reference_ro="postgresql://x/x", **kw)


@pytest.fixture
def client():
    app = create_app(verify_case_on_startup=False, settings=_settings())

    @app.post("/t")
    async def t(request: Request):
        return {"n": len(await request.body())}

    @app.get("/g")
    async def g():
        return {"ok": True}

    @app.get("/db")
    async def db():
        raise psycopg.OperationalError("host=secret-db.internal refused")

    @app.get("/boom")
    async def boom():
        raise RuntimeError("secret path /etc/x")

    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


def test_get_needs_no_csrf(client):
    assert client.get("/g").status_code == 200


def test_valid_post_passes(client):
    assert client.post("/t", content=b"{}", headers=GOOD).json() == {"n": 2}


@pytest.mark.parametrize("drop", ["Origin", "X-Tobstack-CSRF"])
def test_missing_header_is_403(client, drop):
    h = {k: v for k, v in GOOD.items() if k != drop}
    r = client.post("/t", content=b"{}", headers=h)
    assert r.status_code == 403 and "access-control-allow-origin" not in r.headers


def test_wrong_origin_and_content_type_are_403(client):
    assert client.post("/t", content=b"{}", headers={**GOOD, "Origin": "https://evil.example"}).status_code == 403
    assert client.post("/t", content=b"{}", headers={**GOOD, "Content-Type": "text/plain"}).status_code == 403


def test_referer_fallback(client):
    h = {k: v for k, v in GOOD.items() if k != "Origin"}
    assert client.post("/t", content=b"{}", headers={**h, "Referer": ORIGIN + "/page"}).status_code == 200


def test_declared_oversize_is_413(client):
    r = client.post("/t", content=b"x" * 100_001, headers=GOOD)
    assert r.status_code == 413


def test_streamed_oversize_is_413(client):
    def gen():
        for _ in range(11):
            yield b"x" * 10_000
    r = client.post("/t", content=gen(), headers=GOOD)
    assert r.status_code == 413


def test_db_unavailable_is_generic_503(client):
    r = client.get("/db")
    assert r.status_code == 503 and "secret" not in r.text


def test_unexpected_error_is_generic_500(client):
    r = client.get("/boom")
    assert r.status_code == 500 and "secret" not in r.text

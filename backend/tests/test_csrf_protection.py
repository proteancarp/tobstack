"""CSRF and cross-site protection tests (task 8.5; Requirements 12.4, 14.2).

A spy route records every handler invocation, so each rejection test proves the
handler (and therefore any state change) never ran.
"""
import pytest
from app.config import Settings
from app.main import create_app
from fastapi import Request
from fastapi.testclient import TestClient

ORIGIN = "https://lab.example"
GOOD = {"Origin": ORIGIN, "X-Tobstack-CSRF": "1", "Content-Type": "application/json"}
UNSAFE = ["POST", "PUT", "PATCH", "DELETE"]


class Spy:
    def __init__(self) -> None:
        self.calls: list[str] = []


@pytest.fixture
def env():
    spy = Spy()
    settings = Settings(app_env="test", allowed_origins=[ORIGIN], db_url_app="postgresql://x/x",
                        db_url_learner_ro="postgresql://x/x", db_url_reference_ro="postgresql://x/x")
    app = create_app(verify_case_on_startup=False, settings=settings)

    @app.api_route("/spy", methods=UNSAFE + ["GET"])
    async def spy_route(request: Request):
        spy.calls.append(request.method)
        return {"ok": True}

    with TestClient(app, raise_server_exceptions=False) as c:
        yield c, spy


def _send(c, method="POST", headers=None, content=b"{}", **kw):
    return c.request(method, "/spy", content=content, headers=headers, **kw)


def _without(name):
    return {k: v for k, v in GOOD.items() if k != name}


@pytest.mark.parametrize("method", UNSAFE)
def test_valid_request_reaches_handler(env, method):
    c, spy = env
    assert _send(c, method, GOOD).status_code == 200
    assert spy.calls == [method]


@pytest.mark.parametrize("method", UNSAFE)
@pytest.mark.parametrize("headers", [
    _without("X-Tobstack-CSRF"),
    {**GOOD, "X-Tobstack-CSRF": "0"},
    {**GOOD, "X-Tobstack-CSRF": "true"},
    {**GOOD, "X-Tobstack-CSRF": ""},
    _without("Origin"),
    {**GOOD, "Origin": "https://evil.example"},
    {**GOOD, "Origin": "null"},
    {**GOOD, "Origin": "http://lab.example"},          # scheme differs
    {**GOOD, "Origin": "https://lab.example:8443"},    # port differs
    {**GOOD, "Origin": "https://evil.lab.example"},    # subdomain
    {**GOOD, "Origin": "https://lab.example.evil.com"},  # suffix look-alike
    {**GOOD, "Origin": "https://lab.example@evil.com"},  # userinfo trick
    {**_without("Origin"), "Referer": "https://evil.example/lab"},
    {**_without("Origin"), "Referer": "https://lab.example.evil.com/"},
    {**_without("Origin"), "Referer": "not a url"},
    {**GOOD, "Origin": "https://evil.example", "Referer": ORIGIN + "/"},  # Origin wins
    _without("Content-Type"),
    {**GOOD, "Content-Type": "text/plain"},
    {**GOOD, "Content-Type": "application/x-www-form-urlencoded"},
    {**GOOD, "Content-Type": "multipart/form-data; boundary=x"},
    {**GOOD, "Content-Type": "application/jsonp"},
])
def test_rejected_without_running_handler(env, method, headers):
    c, spy = env
    r = _send(c, method, headers)
    assert r.status_code == 403
    assert spy.calls == []


def test_forged_html_form_post_is_rejected(env):
    c, spy = env
    r = c.post("/spy", data={"a": "b"}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403 and spy.calls == []


def test_multipart_upload_rejected(env):
    c, spy = env
    r = c.post("/spy", files={"f": ("f.txt", b"x")},
               headers={"Origin": ORIGIN, "X-Tobstack-CSRF": "1"})
    assert r.status_code == 403 and spy.calls == []


def test_json_content_type_with_charset_accepted(env):
    c, spy = env
    r = _send(c, headers={**GOOD, "Content-Type": "application/json; charset=utf-8"})
    assert r.status_code == 200 and spy.calls == ["POST"]


def test_referer_from_allowed_origin_accepted_when_no_origin(env):
    c, spy = env
    r = _send(c, headers={**_without("Origin"), "Referer": ORIGIN + "/some/page?x=1"})
    assert r.status_code == 200 and spy.calls == ["POST"]


def test_get_needs_no_csrf_and_does_not_require_headers(env):
    c, spy = env
    assert c.get("/spy").status_code == 200


def test_403_body_is_generic(env):
    c, _ = env
    bodies = {
        _send(c, headers=_without("X-Tobstack-CSRF")).text,
        _send(c, headers={**GOOD, "Origin": "https://evil.example"}).text,
        _send(c, headers={**GOOD, "Content-Type": "text/plain"}).text,
    }
    assert len(bodies) == 1  # same body regardless of which check failed
    text = bodies.pop().lower()
    for leak in ("csrf", "origin", "referer", "content-type", "lab.example", "evil"):
        assert leak not in text


def _cors_headers(r):
    return [h for h in r.headers if h.lower().startswith("access-control-")]


def test_no_cors_headers_anywhere(env):
    c, _ = env
    responses = [
        _send(c, headers=GOOD),
        _send(c, headers={**GOOD, "Origin": "https://evil.example"}),
        c.get("/spy", headers={"Origin": ORIGIN}),
        c.get("/spy", headers={"Origin": "https://evil.example"}),
    ]
    preflight = {"Origin": "https://evil.example", "Access-Control-Request-Method": "POST",
                 "Access-Control-Request-Headers": "x-tobstack-csrf,content-type"}
    responses.append(c.options("/spy", headers=preflight))
    responses.append(c.options("/spy", headers={**preflight, "Origin": ORIGIN}))
    for r in responses:
        assert _cors_headers(r) == []


def test_preflight_never_reaches_handler_or_grants_access(env):
    c, spy = env
    r = c.options("/spy", headers={"Origin": ORIGIN, "Access-Control-Request-Method": "POST"})
    assert r.status_code in (403, 405)
    assert spy.calls == []

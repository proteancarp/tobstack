"""API integration tests for the hint endpoints (task 13.2).

**Validates: Requirements 9.1, 9.3, 9.4, 9.11, 10.12**
"""
from __future__ import annotations

import uuid

from tests.integration.test_api_reasoning import HDR, env  # noqa: F401  (fixture reuse)


async def test_no_session_defaults_and_none_created(env):  # noqa: F811
    async with env.client() as c:
        r = await c.get("/api/assistance-levels")
    assert r.status_code == 200
    assert r.json() == {"investigation": {"level": "Unaided", "hints": []},
                        "transfer": {"level": "Not_Attempted", "hints": []}}
    assert env.session_count() == 0


async def test_hint_flow_and_levels(env):  # noqa: F811
    async with env.session_client() as c:
        r = await c.post("/api/hints", headers=HDR,
                         json={"phase": "investigation", "stage": "brief"})
        assert r.status_code == 200, r.text
        h = r.json()["hint"]
        assert h["tier"] == 1 and h["phase"] == "investigation" and h["stage"] == "brief"
        assert h["text"] and h["hint_id"]

        r = await c.post("/api/hints", headers=HDR,
                         json={"phase": "investigation", "stage": "brief", "requested_tier": 3})
        assert r.json()["hint"]["tier"] == 3

        lv = (await c.get("/api/assistance-levels")).json()
        assert lv["investigation"]["level"] == "Heavy"
        assert [x["tier"] for x in lv["investigation"]["hints"]] == [1, 3]
        assert lv["transfer"] == {"level": "Not_Attempted", "hints": []}

        r = await c.post("/api/hints", headers=HDR,
                         json={"phase": "investigation", "stage": "brief"})
        assert r.json()["hint"]["tier"] == 2
        r = await c.post("/api/hints", headers=HDR,
                         json={"phase": "investigation", "stage": "brief"})
        body = r.json()
        assert r.status_code == 200 and body["no_more_hints"] is True
        assert body["hint"] is None and body["message"]


async def test_transfer_before_start_is_409(env):  # noqa: F811
    async with env.session_client() as c:
        r = await c.post("/api/hints", headers=HDR,
                         json={"phase": "transfer", "stage": "transfer"})
        assert r.status_code == 409
        assert "Transfer" in r.json()["detail"]
        lv = (await c.get("/api/assistance-levels")).json()
        assert lv["transfer"]["level"] == "Not_Attempted"


async def test_invalid_requests_are_422(env):  # noqa: F811
    async with env.session_client() as c:
        for body in ({"phase": "investigation", "stage": "nope"},
                     {"phase": "investigation", "stage": "brief", "requested_tier": 9},
                     {"phase": "bogus", "stage": "brief"}):
            r = await c.post("/api/hints", headers=HDR, json=body)
            assert r.status_code == 422, body


async def test_hint_post_requires_csrf_header(env):  # noqa: F811
    async with env.session_client() as c:
        bad = {k: v for k, v in HDR.items() if k != "X-Tobstack-CSRF"}
        r = await c.post("/api/hints", headers=bad,
                         json={"phase": "investigation", "stage": "brief"})
        assert r.status_code == 403


async def test_hints_are_session_isolated(env):  # noqa: F811
    async with env.session_client() as a:
        await a.post("/api/hints", headers=HDR,
                     json={"phase": "investigation", "stage": "brief"})
    async with env.session_client() as b:
        lv = (await b.get("/api/assistance-levels")).json()
        assert lv["investigation"] == {"level": "Unaided", "hints": []}
    assert uuid  # keep import used

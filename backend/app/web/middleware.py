"""Transport cap and cross-site request protection (Requirements 4.10, 12.4, 14.11).

Pure ASGI middleware, installed first so refused requests never reach a handler:

  1. Transport cap: a request whose Content-Length exceeds the cap gets 413 before any
     body is read; bodies without Content-Length are counted while streamed and cut off
     with 413 once they exceed the cap. Nothing is recorded or counted by the limiter.
  2. For POST/PUT/PATCH/DELETE: JSON content type, an allowlisted Origin (or Referer
     origin) and ``X-Tobstack-CSRF: 1`` are all required, else a generic 403.

No CORS headers are ever emitted. Response bodies are fixed strings.
"""
from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from urllib.parse import urlsplit

from starlette.types import ASGIApp, Message, Receive, Scope, Send

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
CSRF_HEADER = b"x-tobstack-csrf"

# (allowed_origins, body_cap_bytes), resolved per request so settings stay lazy.
SecurityConfig = Callable[[], tuple[Iterable[str], int]]


class _BodyTooLarge(Exception):
    pass


def _origin_of(value: str) -> str | None:
    parts = urlsplit(value)
    if not parts.scheme or not parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}".lower()


def _json_response(status: int, detail: str) -> tuple[Message, Message]:
    body = json.dumps({"detail": detail}).encode()
    return (
        {"type": "http.response.start", "status": status,
         "headers": [(b"content-type", b"application/json"),
                     (b"content-length", str(len(body)).encode())]},
        {"type": "http.response.body", "body": body},
    )


class SecurityMiddleware:
    def __init__(self, app: ASGIApp, config: SecurityConfig) -> None:
        self.app = app
        self._config = config

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        origins, cap = self._config()
        headers = {k.lower(): v for k, v in scope["headers"]}

        declared = headers.get(b"content-length")
        if declared is not None:
            try:
                too_big = int(declared) > cap
            except ValueError:
                too_big = False
                await self._send(send, 400, "Bad request.")
                return
            if too_big:
                await self._send(send, 413, "Request body is too large.")
                return

        if scope["method"] in UNSAFE_METHODS and not self._csrf_ok(headers, origins):
            await self._send(send, 403, "Request refused.")
            return

        seen = 0
        started = False

        async def counting_receive() -> Message:
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > cap:
                    raise _BodyTooLarge
            return message

        async def tracking_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counting_receive, tracking_send)
        except _BodyTooLarge:
            if not started:
                await self._send(send, 413, "Request body is too large.")

    @staticmethod
    async def _send(send: Send, status: int, detail: str) -> None:
        start, body = _json_response(status, detail)
        await send(start)
        await send(body)

    @staticmethod
    def _csrf_ok(headers: dict[bytes, bytes], origins: Iterable[str]) -> bool:
        ctype = headers.get(b"content-type", b"").decode("latin-1")
        if ctype.split(";")[0].strip().lower() != "application/json":
            return False
        if headers.get(CSRF_HEADER, b"").strip() != b"1":
            return False
        allowed = {o.rstrip("/").lower() for o in origins}
        origin = headers.get(b"origin")
        if origin is not None:
            candidate = origin.decode("latin-1").rstrip("/").lower()
        else:
            referer = headers.get(b"referer")
            candidate = _origin_of(referer.decode("latin-1")) if referer else None
        return candidate is not None and candidate in allowed

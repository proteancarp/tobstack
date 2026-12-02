"""FastAPI dependencies for the current session.

The lab_app pool is expected at `app.state.app_pool` (created by the app wiring in task 9.1).

  current_session:   resolve the cookie; on a missing/invalid token create a new session,
                     set `request.state.new_session = True` and the cookie. On non-GET
                     requests (and always for bootstrap, see `bootstrap_session`) the
                     activity time is touched (throttled) and the cookie refreshed
                     (sliding 30-day Max-Age).
  existing_session:  resolve only; None when missing/invalid. Never writes (safe for GET).
"""
from __future__ import annotations

from fastapi import Depends, Request, Response

from app.config import get_settings
from app.sessions.cookies import CookieSpec, cookie_spec, set_session_cookie
from app.sessions.service import SessionContext, SessionService


def get_cookie_spec(request: Request) -> CookieSpec:
    s = getattr(request.app.state, "settings", None) or get_settings()
    return cookie_spec(s.app_env)


def get_session_service(request: Request) -> SessionService:
    return SessionService(request.app.state.app_pool)


def _token(request: Request, spec: CookieSpec) -> str | None:
    return request.cookies.get(spec.name)


async def existing_session(
    request: Request,
    service: SessionService = Depends(get_session_service),
    spec: CookieSpec = Depends(get_cookie_spec),
) -> SessionContext | None:
    return await service.resolve_session(_token(request, spec))


async def _resolve_or_create(
    request: Request, response: Response, service: SessionService, spec: CookieSpec,
    *, touch: bool,
) -> SessionContext:
    token = _token(request, spec)
    ctx = await service.resolve_session(token)
    request.state.new_session = ctx is None
    if ctx is None:
        ctx, token = await service.create_session()
        set_session_cookie(response, spec, token)
    elif touch:
        await service.touch(ctx.session_id)
        set_session_cookie(response, spec, token)  # type: ignore[arg-type]
    return ctx


async def current_session(
    request: Request, response: Response,
    service: SessionService = Depends(get_session_service),
    spec: CookieSpec = Depends(get_cookie_spec),
) -> SessionContext:
    """Resolve or create; touches and refreshes the cookie on non-GET requests."""
    return await _resolve_or_create(request, response, service, spec,
                                    touch=request.method != "GET")


async def bootstrap_session(
    request: Request, response: Response,
    service: SessionService = Depends(get_session_service),
    spec: CookieSpec = Depends(get_cookie_spec),
) -> SessionContext:
    """For POST /api/session/bootstrap: always touches and refreshes the cookie."""
    return await _resolve_or_create(request, response, service, spec, touch=True)

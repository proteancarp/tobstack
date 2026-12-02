from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from psycopg import OperationalError
from psycopg_pool import PoolClosed, PoolTimeout, TooManyRequests

from app.config import Settings, get_settings
from app.logging_policy import install_logging_policy
from app.web.errors import register_error_handlers
from app.web.middleware import SecurityMiddleware

log = logging.getLogger("tobstack.app")

_DB_UNAVAILABLE = (OperationalError, PoolTimeout, PoolClosed, TooManyRequests)


async def _db_unavailable(_request: Request, _exc: Exception) -> JSONResponse:
    # Generic body only; stored session data is untouched (Requirement 14.11).
    return JSONResponse(
        {"detail": "The service is temporarily unavailable. Your work is saved. "
                   "Please try again in a moment."},
        status_code=503)


async def _unexpected(_request: Request, exc: Exception) -> JSONResponse:
    log.error("unhandled error: %s", type(exc).__name__)  # type only, no message/trace
    return JSONResponse(
        {"detail": "Something went wrong on our side. Please try again."}, status_code=500)


def create_app(
    *,
    verify_case_on_startup: bool | None = None,
    settings: Settings | None = None,
    app_pool=None,
    learner_pool=None,
    reference_pool=None,
    open_pools: bool | None = None,
) -> FastAPI:
    """Build the app.

    verify_case_on_startup=None defers to Settings (VERIFY_CASE_ON_STARTUP, default true).
    Unit tests pass False so no database or settings are needed. A violation raises
    during startup, so the process does not begin serving.

    Pools: injected pools are used as given and are NOT opened or closed here (the
    caller owns them). Otherwise, when ``open_pools`` is true, the lab_app,
    lab_learner_ro and lab_reference_ro pools are created from settings and opened and
    closed in the lifespan. ``open_pools=None`` means: open them unless
    verify_case_on_startup is False, or app_env is "test" (no database needed).
    """

    def cfg() -> Settings:
        return settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        from app.execution.executor import QueryExecutor, make_pool
        from app.execution.rate_limiter import SlidingWindowLimiter

        enabled = verify_case_on_startup
        s = settings
        if enabled is None:
            s = cfg()
            enabled = s.verify_case_on_startup and s.app_env != "test"
        if enabled:
            import anyio

            from app.case.check import verify_and_cache
            s = s or cfg()
            await anyio.to_thread.run_sync(
                verify_and_cache, s.db_url_reference_ro.get_secret_value())

        owned = []
        want = open_pools
        if want is None:
            want = verify_case_on_startup is not False
            if want:
                s = s or cfg()
                want = s.app_env != "test"
        pools = {"app_pool": app_pool, "learner_pool": learner_pool,
                 "reference_pool": reference_pool}
        if want:
            s = s or cfg()
            urls = {"app_pool": s.db_url_app, "learner_pool": s.db_url_learner_ro,
                    "reference_pool": s.db_url_reference_ro}
            # learner max_size stays below the lab_learner_ro connection limit (10)
            sizes = {"app_pool": 8, "learner_pool": 8, "reference_pool": 2}
            for name, pool in pools.items():
                if pool is None:
                    pool = make_pool(urls[name].get_secret_value(), max_size=sizes[name])
                    await pool.open()
                    owned.append(pool)
                    pools[name] = pool
        for name, pool in pools.items():
            setattr(app.state, name, pool)

        limiter = SlidingWindowLimiter()
        app.state.limiter = limiter
        if pools["app_pool"] is not None and pools["learner_pool"] is not None:
            max_chars = (s or settings).max_query_chars if (s or settings) else 20_000
            app.state.executor = QueryExecutor(
                pools["learner_pool"], pools["app_pool"], limiter, max_query_chars=max_chars)
        limiter.start_sweeper()
        try:
            yield
        finally:
            await limiter.stop_sweeper()
            for pool in owned:
                await pool.close()

    app = FastAPI(title="SQL Investigation Lab", docs_url=None, redoc_url=None,
                  lifespan=lifespan)

    def security_config():
        s = cfg()
        return s.allowed_origins, s.transport_body_cap_bytes

    app.add_middleware(SecurityMiddleware, config=security_config)
    from app.api import assistance as assistance_api
    from app.api import case as case_api
    from app.api import challenges as challenges_api
    from app.api import queries as queries_api
    from app.api import reasoning as reasoning_api
    from app.api import report as report_api
    from app.api import session as session_api
    from app.api import summary as summary_api
    from app.api import transfer as transfer_api
    for module in (session_api, case_api, queries_api, reasoning_api, assistance_api,
                   challenges_api, report_api, transfer_api, summary_api):
        app.include_router(module.router)
    if settings is not None:
        app.state.settings = settings
    for exc in _DB_UNAVAILABLE:
        app.add_exception_handler(exc, _db_unavailable)
    app.add_exception_handler(Exception, _unexpected)
    register_error_handlers(app)
    install_logging_policy()
    return app


app = create_app()

"""One learner-readable error body shape, ``{"detail": "<text>"}`` (Requirements 4.9, 4.10).

Framework-generated errors (request validation, HTTP errors) are mapped here so no
field values, schema internals or stack traces reach the client. Status codes are
unchanged.
"""
from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

VALIDATION_MESSAGE = "The request was not valid. Check the fields you sent and try again."


async def _validation(_request: Request, _exc: RequestValidationError) -> JSONResponse:
    return JSONResponse({"detail": VALIDATION_MESSAGE}, status_code=422)


async def _http(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
    detail = exc.detail if isinstance(exc.detail, str) else "Request could not be completed."
    return JSONResponse({"detail": detail}, status_code=exc.status_code,
                        headers=getattr(exc, "headers", None))


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(RequestValidationError, _validation)
    app.add_exception_handler(StarletteHTTPException, _http)

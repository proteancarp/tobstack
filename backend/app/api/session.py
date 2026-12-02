from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.api.schemas import BootstrapResponse
from app.sessions.deps import bootstrap_session
from app.sessions.service import SessionContext

router = APIRouter(prefix="/api/session", tags=["session"])

NEW_SESSION_NOTICE = (
    "Your earlier work is not available in this browser, so a new investigation was started.")


@router.post("/bootstrap", response_model=BootstrapResponse)
async def bootstrap(request: Request, _ctx: SessionContext = Depends(bootstrap_session)):
    new = bool(getattr(request.state, "new_session", False))
    return BootstrapResponse(new_session=new, notice=NEW_SESSION_NOTICE if new else None)

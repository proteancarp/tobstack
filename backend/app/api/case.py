from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from app.api.schemas import BriefResponse, ColumnOut, SchemaResponse, TableOut
from app.case import content
from app.case.dashboard import load_dashboard_figure

router = APIRouter(prefix="/api/case", tags=["case"])


@router.get("/brief", response_model=BriefResponse)
async def brief(request: Request):
    state = request.app.state
    figure = getattr(state, "dashboard_figure", None)
    if figure is None:
        pool = getattr(state, "reference_pool", None)
        if pool is None:
            raise HTTPException(503, "The service is temporarily unavailable. Please try again.")
        figure = await load_dashboard_figure(pool)
        state.dashboard_figure = figure
    return BriefResponse(
        title=content.INCIDENT_TITLE, summary=content.INCIDENT_SUMMARY,
        dashboard_figure_minor_units=figure,
        dashboard_figure_display=content.format_usd(figure),
        finance_dispute=content.FINANCE_DISPUTE,
        business_rules=list(content.BUSINESS_RULES),
        currency_note=content.CURRENCY_NOTE)


@router.get("/schema", response_model=SchemaResponse)
async def schema():
    return SchemaResponse(tables=[
        TableOut(name=t.name, description=t.description,
                 columns=[ColumnOut(**c.__dict__) for c in t.columns])
        for t in content.schema_view()])

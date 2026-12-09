"""Academic summary (app/reports/academic_summary.py): on screen, and the same figures as a PDF with graphs."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from app.auth.permissions import Permissions
from app.core.database import get_db
from app.core.dependencies import CurrentUser, require_permission
from app.core.storage import SAFE_SERVE_HEADERS
from app.reports.academic_summary import AcademicSummary, parse_terms, render_pdf

router = APIRouter(prefix="/reports/academic-summary", tags=["reports"])
overview = require_permission(Permissions.INSTITUTE_OVERVIEW)


@router.get("/terms", summary="Terms to choose from (open ones first)")
async def summary_terms(current_user: CurrentUser = Depends(overview), db=Depends(get_db)) -> list[dict]:
    return await AcademicSummary(db).terms()


@router.get("", summary="Teacher checklist, results still to do, class attendance, weekly trend, programs and at-risk students (terms=A||B)")
async def summary(terms: str, current_user: CurrentUser = Depends(overview), db=Depends(get_db)) -> dict:
    return await AcademicSummary(db).build(parse_terms(terms))


@router.get("/pdf", summary="The same summary as a PDF with graphs, to print or share")
async def summary_pdf(terms: str, current_user: CurrentUser = Depends(overview), db=Depends(get_db)) -> Response:
    report = await AcademicSummary(db).build(parse_terms(terms))
    pdf = await run_in_threadpool(render_pdf, report)
    name = f"academic-summary-{report['to_date']:%Y-%m-%d}.pdf"
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store", **SAFE_SERVE_HEADERS})

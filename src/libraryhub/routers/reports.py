"""Staff reports and the health check."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import text

from libraryhub import services
from libraryhub.deps import DB, Now, Staff
from libraryhub.schemas import HealthOut, PopularItem, PopularOut, SummaryOut

router = APIRouter()


@router.get("/reports/summary", response_model=SummaryOut, tags=["reports"], summary="Library-wide counts (staff)")
def summary(_staff: Staff, db: DB, now: Now) -> SummaryOut:
    return SummaryOut(**services.summary(db, now=now))


@router.get("/reports/popular", response_model=PopularOut, tags=["reports"], summary="Most borrowed books (staff)")
def popular(
    _staff: Staff,
    db: DB,
    now: Now,
    days: Annotated[int, Query(ge=1, le=365)] = 30,
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
) -> PopularOut:
    items = services.popular(db, now=now, days=days, limit=limit)
    return PopularOut(days=days, items=[PopularItem(**i) for i in items])


@router.get("/health", response_model=HealthOut, tags=["meta"], summary="Liveness and database check")
def health(db: DB) -> HealthOut:
    db.execute(text("SELECT 1"))
    return HealthOut(status="ok", database="ok")

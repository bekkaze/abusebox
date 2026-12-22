from datetime import UTC, date, datetime, time, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.core.security import get_current_user
from app.db.session import get_db
from app.models import User
from app.services.app_settings import get_app_settings
from app.services.outcomes import outcomes, outcomes_csv

router = APIRouter(prefix="/outcomes", tags=["outcomes"])

_MAX_DAYS = 730


def _period(
    days: int = Query(30, ge=1, le=_MAX_DAYS, description="Length of the period, ending now. Ignored when `start` is given."),
    start: date | None = Query(None, description="First day, UTC."),
    end: date | None = Query(None, description="Last day, UTC, included. Defaults to today."),
) -> tuple[datetime, datetime]:
    now = datetime.now(UTC)
    if start is None:
        if end is not None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Give a start date as well.")
        return now - timedelta(days=days), now
    first = datetime.combine(start, time.min, UTC)
    last = min(datetime.combine(end, time.min, UTC) + timedelta(days=1), now) if end else now
    if first >= last:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The start date must come before the end date and not be in the future.")
    if last - first > timedelta(days=_MAX_DAYS):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"The period can be at most {_MAX_DAYS} days.")
    return first, last


def _report(db: Session, user: User, period: tuple[datetime, datetime]) -> dict:
    return outcomes(db, user.id, start=period[0], end=period[1], retention_days=get_app_settings(db).history_retention_days)


@router.get("/")
def get_outcomes(
    period: tuple[datetime, datetime] = Depends(_period),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Listings and removals over a period and the equal one before it.

    Totals for this account's assets only, with no hostname or address in them.
    """
    return _report(db, user, period)


@router.get("/export/")
def export_outcomes(
    export_format: Literal["csv", "json"] = Query("csv", alias="format"),
    period: tuple[datetime, datetime] = Depends(_period),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The same totals as a file. Nothing in it identifies an asset."""
    data = _report(db, user, period)
    name = f"abusebox-outcomes-{data['current']['start'][:10]}-to-{data['current']['end'][:10]}.{export_format}"
    headers = {"Content-Disposition": f'attachment; filename="{name}"'}
    if export_format == "json":
        return JSONResponse(data, headers=headers)
    return Response(outcomes_csv(data), media_type="text/csv", headers=headers)

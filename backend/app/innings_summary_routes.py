from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.innings_summary import completed_innings, scan_innings
from app.innings_summary_models import InningsHistoryVersion, InningsSummary
from app.models import Match

router = APIRouter()


def serialize(match_id, innings, row, source_version=0):
    stale = row is not None and row.source_version != source_version
    return {"match_id": match_id, "innings": innings,
            "status": row.status if row and not stale else "pending",
            "statistics": row.statistics if row and not stale else None,
            "highlights": row.highlights if row and not stale else []}


@router.get("/api/matches/{match_id}/innings-summaries")
def list_summaries(match_id: str, db: Session = Depends(get_db),
                   before: int | None = Query(None, ge=1), limit: int = Query(50, ge=1, le=100)):
    if db.get(Match, match_id) is None:
        raise HTTPException(404, "Match not found")
    scanned = db.execute(scan_innings(match_id=match_id, before=before, limit=limit + 1)).mappings()
    innings = [row["innings"] for row in scanned if row["complete"]][:limit]
    rows = {row.innings: row for row in db.scalars(select(InningsSummary).where(
        InningsSummary.match_id == match_id, InningsSummary.innings.in_(innings)))} if innings else {}
    versions = {row.innings: row.version for row in db.scalars(select(InningsHistoryVersion).where(
        InningsHistoryVersion.match_id == match_id,
        InningsHistoryVersion.innings.in_(innings)))} if innings else {}
    return {"summaries": [serialize(match_id, n, rows.get(n), versions.get(n, 0))
                          for n in innings]}


@router.get("/api/matches/{match_id}/innings/{innings}/summary")
def get_summary(match_id: str, innings: int, db: Session = Depends(get_db)):
    if db.get(Match, match_id) is None:
        raise HTTPException(404, "Match not found")
    if not db.execute(completed_innings(match_id, innings)).first():
        raise HTTPException(404, "Completed innings not found")
    version = db.scalar(select(InningsHistoryVersion.version).where(
        InningsHistoryVersion.match_id == match_id,
        InningsHistoryVersion.innings == innings,
    )) or 0
    return serialize(match_id, innings, db.get(InningsSummary, (match_id, innings)), version)

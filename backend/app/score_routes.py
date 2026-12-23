"""Read the latest stored score snapshot without transferring the entire feed."""
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ball_models import Ball
from app.ball_routes import BallResponse
from app.database import get_db
from app.models import Match

router = APIRouter()


class ScoreResponse(BaseModel):
    ball: BallResponse | None


@router.get("/api/matches/{match_id}/score", response_model=ScoreResponse)
def get_score(match_id: str, db: Session = Depends(get_db)):
    if db.get(Match, match_id) is None:
        raise HTTPException(status_code=404, detail="Match not found")
    ball = db.scalar(select(Ball).where(Ball.match_id == match_id).order_by(Ball.seq.desc()).limit(1))
    return {"ball": ball}


class HistoryResponse(BaseModel):
    balls: list[BallResponse]
    has_older: bool


@router.get("/api/matches/{match_id}/history", response_model=HistoryResponse)
def get_history(
    match_id: str,
    before: int | None = Query(default=None, ge=1),
    limit: int = Query(default=120, ge=1, le=500),
    db: Session = Depends(get_db),
):
    if db.get(Match, match_id) is None:
        raise HTTPException(status_code=404, detail="Match not found")
    stmt = select(Ball).where(Ball.match_id == match_id)
    if before is not None:
        stmt = stmt.where(Ball.seq < before)
    rows = list(db.scalars(stmt.order_by(Ball.seq.desc()).limit(limit + 1)))
    return {"balls": list(reversed(rows[:limit])), "has_older": len(rows) > limit}

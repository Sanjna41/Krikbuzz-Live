from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ball_models import Ball
from app.database import get_db
from app.models import Match

router = APIRouter()


class BallResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    seq: int
    match_id: str
    innings: int
    over_number: int
    ball_number: int
    runs_off_bat: int
    extras: int
    extra_type: str | None
    total_runs: int
    is_legal: bool
    is_wicket: bool
    wicket_type: str | None
    timestamp: datetime
    innings_runs: int
    innings_wickets: int
    legal_balls: int
    overs: str
    run_rate: float | None


class BallsResponse(BaseModel):
    balls: list[BallResponse]


@router.get("/api/matches/{match_id}/balls", response_model=BallsResponse)
def get_balls(match_id: str, since: int = Query(default=0, ge=0), db: Session = Depends(get_db)):
    if db.get(Match, match_id) is None:
        raise HTTPException(status_code=404, detail="Match not found")
    balls = db.scalars(
        select(Ball).where(Ball.match_id == match_id, Ball.seq > since).order_by(Ball.seq)
    ).all()
    return {"balls": balls}

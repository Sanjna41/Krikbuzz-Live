from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import get_current_user
from app.models import Match, User
from app.prediction_models import OverResult, Prediction
from app.predictions import BUCKETS, TERMINAL_STATUSES, backfill_results, bucket_for, next_over

router = APIRouter()
Bucket = Literal["0-5", "6-10", "11+"]


class PredictionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    innings: int = Field(ge=1)
    over: int = Field(ge=0, le=19)
    bucket: Bucket


class PredictionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    innings: int
    over_number: int
    bucket: Bucket
    status: str
    points: int | None
    actual_bucket: Bucket | None


def get_match(db: Session, match_id: str, lock: bool = False) -> Match:
    stmt = select(Match).where(Match.id == match_id)
    match = db.scalar(stmt.with_for_update() if lock else stmt)
    if match is None:
        raise HTTPException(404, "Match not found")
    return match


@router.get("/api/matches/{match_id}/prediction-options")
def options(match_id: str, db: Session = Depends(get_db)):
    match = get_match(db, match_id)
    target = None if match.status.lower() in TERMINAL_STATUSES else next_over(db, match_id)
    return {"buckets": BUCKETS, "target": {"innings": target[0], "over": target[1]} if target else None}


@router.post("/api/matches/{match_id}/predictions", response_model=PredictionResponse, status_code=201)
def submit(match_id: str, data: PredictionRequest, user: User = Depends(get_current_user),
           db: Session = Depends(get_db)):
    if user.role != "fan":
        raise HTTPException(403, "Only fans can submit predictions")
    # Delivery writers take this same lock. The check and insert cannot race an over start.
    match = get_match(db, match_id, lock=True)
    existing = db.scalar(select(Prediction.id).where(
        Prediction.match_id == match_id, Prediction.user_id == user.id,
        Prediction.innings == data.innings, Prediction.over_number == data.over
    ))
    if existing is not None:
        raise HTTPException(409, "You have already predicted this over")
    target = next_over(db, match_id)
    if match.status.lower() in TERMINAL_STATUSES or target != (data.innings, data.over):
        raise HTTPException(409, "This over is not open for predictions")
    prediction = Prediction(match_id=match_id, user_id=user.id, innings=data.innings,
                            over_number=data.over, bucket=data.bucket)
    try:
        db.add(prediction)
        db.commit()
        db.refresh(prediction)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Prediction already exists") from None
    return prediction


@router.get("/api/matches/{match_id}/predictions/me", response_model=list[PredictionResponse])
def mine(match_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_match(db, match_id)
    return list(db.scalars(select(Prediction).where(
        Prediction.match_id == match_id, Prediction.user_id == user.id
    ).order_by(Prediction.innings, Prediction.over_number)))


@router.get("/api/matches/{match_id}/prediction-results")
def results(match_id: str, db: Session = Depends(get_db)):
    get_match(db, match_id, lock=True)
    backfill_results(db, match_id)
    db.commit()
    rows = db.scalars(select(OverResult).where(OverResult.match_id == match_id)
                      .order_by(OverResult.innings, OverResult.over_number))
    return [{"innings": r.innings, "over": r.over_number, "runs": r.runs,
             "bucket": bucket_for(r.runs)} for r in rows]


@router.get("/api/matches/{match_id}/leaderboard")
def leaderboard(match_id: str, db: Session = Depends(get_db)):
    get_match(db, match_id)
    rows = db.execute(select(
        User.id, User.name, func.coalesce(func.sum(Prediction.points), 0),
        func.sum(case(((Prediction.status == "scored") & (Prediction.points == 10), 1), else_=0))
    ).join(Prediction, Prediction.user_id == User.id).where(Prediction.match_id == match_id)
      .group_by(User.id, User.name).order_by(func.coalesce(func.sum(Prediction.points), 0).desc(), User.id))
    output = []
    previous = None
    rank = 0
    for index, (user_id, name, points, correct) in enumerate(rows, 1):
        if points != previous:
            rank = index
        output.append({"rank": rank, "user_id": user_id, "username": name,
                       "total_points": points, "correct_predictions": correct})
        previous = points
    return output

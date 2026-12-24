from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ball_models import Ball
from app.commentary_models import BallCommentary
from app.database import get_db
from app.models import Match

router = APIRouter()


@router.get("/api/matches/{match_id}/commentary")
def get_commentary(match_id: str, since: int = Query(0, ge=0),
                   through: int = Query(..., ge=1), db: Session = Depends(get_db)):
    if through <= since or through - since > 500:
        raise HTTPException(422, "Request a range of 1 to 500 sequences")
    if db.get(Match, match_id) is None:
        raise HTTPException(404, "Match not found")
    rows = db.execute(select(Ball.seq, Ball.innings, BallCommentary.text, BallCommentary.source)
                      .join(BallCommentary, BallCommentary.ball_id == Ball.id)
                      .where(Ball.match_id == match_id, Ball.seq > since, Ball.seq <= through)
                      .order_by(Ball.seq))
    return {"commentary": [dict(seq=seq, innings=innings, text=text, source=source)
                           for seq, innings, text, source in rows]}

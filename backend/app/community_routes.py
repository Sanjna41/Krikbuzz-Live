from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app import ai_service
from app.ball_models import Ball
from app.community_models import ChatAttempt, ChatMessage
from app.database import get_db
from app.dependencies import get_current_user
from app.event_outbox_models import enqueue
from app.models import Match, User
from app.match_intelligence import answer_match

router = APIRouter()
CHAT_LIMIT = 5
CHAT_WINDOW_SECONDS = 10


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    text: str = Field(min_length=1, max_length=500)


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=500)


class ChatResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    text: str
    created_at: datetime
    user_id: int


def require_match(db: Session, match_id: str, lock: bool = False) -> None:
    stmt = select(Match.id).where(Match.id == match_id)
    if db.scalar(stmt.with_for_update() if lock else stmt) is None:
        raise HTTPException(404, "Match not found")


@router.post("/api/matches/{match_id}/chat", response_model=ChatResponse, status_code=201)
def send_chat(match_id: str, data: ChatRequest, user: User = Depends(get_current_user),
              db: Session = Depends(get_db)):
    user_id = user.id
    require_match(db, match_id, lock=True)
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(seconds=CHAT_WINDOW_SECONDS)
    db.execute(delete(ChatAttempt).where(ChatAttempt.match_id == match_id,
               ChatAttempt.user_id == user_id, ChatAttempt.created_at <= cutoff))
    attempts = db.scalar(select(func.count()).select_from(ChatAttempt).where(
        ChatAttempt.match_id == match_id, ChatAttempt.user_id == user_id))
    if attempts >= CHAT_LIMIT:
        raise HTTPException(429, "Too many messages. Please wait before trying again.",
                            headers={"Retry-After": str(CHAT_WINDOW_SECONDS)})
    db.add(ChatAttempt(match_id=match_id, user_id=user_id, created_at=now))
    db.commit()
    # Count attempts even when moderation rejects them or the provider is unavailable.
    if not ai_service.moderate(data.text):
        raise HTTPException(422, "This message did not pass moderation")
    # Serialize ID allocation and commit for this match, after moderation.
    require_match(db, match_id, lock=True)
    message = ChatMessage(match_id=match_id, user_id=user_id, text=data.text)
    db.add(message)
    db.flush()
    enqueue(db, "chat", match_id, message.id)
    db.commit()
    db.refresh(message)
    return message


@router.get("/api/matches/{match_id}/chat", response_model=list[ChatResponse])
def list_chat(match_id: str, db: Session = Depends(get_db), after_id: int | None = Query(default=None, ge=0)):
    require_match(db, match_id)
    if after_id is not None:
        return list(db.scalars(select(ChatMessage).where(
            ChatMessage.match_id == match_id, ChatMessage.id > after_id
        ).order_by(ChatMessage.id).limit(50)))
    rows = list(db.scalars(select(ChatMessage).where(ChatMessage.match_id == match_id)
                           .order_by(ChatMessage.id.desc()).limit(50)))
    return list(reversed(rows))


@router.post("/api/matches/{match_id}/ask")
def ask(match_id: str, data: AskRequest, db: Session = Depends(get_db)):
    require_match(db, match_id)
    return {"answer": answer_match(db, match_id, data.question)}

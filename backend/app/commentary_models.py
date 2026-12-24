from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class BallCommentary(Base):
    __tablename__ = "ball_commentary"
    __table_args__ = (
        CheckConstraint("source IN ('ai', 'fallback')", name="ck_commentary_source"),
        CheckConstraint("attempts > 0", name="ck_commentary_attempts"),
    )

    # The ball supplies match, innings and sequence. One row per stored ball.
    ball_id: Mapped[int] = mapped_column(ForeignKey("balls.id"), primary_key=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String(8), nullable=False)
    attempts: Mapped[int] = mapped_column(nullable=False)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

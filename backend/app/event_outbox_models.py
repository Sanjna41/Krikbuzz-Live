from datetime import datetime

from sqlalchemy import DateTime, Index, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class RealtimeOutbox(Base):
    __tablename__ = "realtime_outbox"
    __table_args__ = (
        UniqueConstraint("kind", "match_id", "source_id", name="uq_realtime_source"),
        Index("ix_realtime_pending", "published_at", "next_attempt_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    match_id: Mapped[str] = mapped_column(String(255))
    source_id: Mapped[int] = mapped_column(Integer)
    attempts: Mapped[int] = mapped_column(default=0, server_default="0")
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    lease_token: Mapped[str | None] = mapped_column(String(36))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


def enqueue(db, kind: str, match_id: str, source_id: int) -> None:
    """Insert alongside the source record in the caller's transaction."""
    db.add(RealtimeOutbox(kind=kind, match_id=match_id, source_id=source_id))

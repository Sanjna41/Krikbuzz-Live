from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class GeminiBudgetState(Base):
    __tablename__ = "gemini_budget_state"
    __table_args__ = (CheckConstraint("id = 1", name="ck_gemini_budget_singleton"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    cooldown_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_throttle_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    throttle_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class GeminiReservation(Base):
    __tablename__ = "gemini_reservations"
    __table_args__ = (CheckConstraint("kind IN ('commentary', 'summary', 'interactive', 'ask')", name="ck_gemini_reservation_kind"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)

from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Ball(Base):
    __tablename__ = "balls"
    __table_args__ = (
        UniqueConstraint("match_id", "seq", name="uq_balls_match_seq"),
        Index("ix_balls_match_innings_seq", "match_id", "innings", "seq",
              postgresql_include=["legal_balls", "innings_wickets"]),
        CheckConstraint("seq > 0 AND innings > 0", name="ck_balls_sequence"),
        CheckConstraint("over_number BETWEEN 0 AND 19 AND ball_number BETWEEN 1 AND 6", name="ck_balls_position"),
        CheckConstraint("runs_off_bat >= 0 AND extras >= 0 AND total_runs = runs_off_bat + extras", name="ck_balls_runs"),
        CheckConstraint(
            "(extra_type IS NULL AND extras = 0 AND is_legal) OR "
            "(extra_type IS NOT NULL AND extra_type IN ('wide', 'no_ball') AND extras > 0 AND NOT is_legal) OR "
            "(extra_type IS NOT NULL AND extra_type IN ('bye', 'leg_bye') AND extras > 0 AND is_legal)",
            name="ck_balls_extras",
        ),
        CheckConstraint("(is_wicket AND wicket_type IS NOT NULL) OR (NOT is_wicket AND wicket_type IS NULL)", name="ck_balls_wicket"),
        CheckConstraint(
            "innings_runs >= 0 AND innings_wickets BETWEEN 0 AND 10 AND legal_balls BETWEEN 0 AND 120",
            name="ck_balls_snapshot",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    match_id: Mapped[str] = mapped_column(ForeignKey("matches.id"), nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    innings: Mapped[int] = mapped_column(Integer, nullable=False)
    over_number: Mapped[int] = mapped_column(Integer, nullable=False)
    ball_number: Mapped[int] = mapped_column(Integer, nullable=False)
    runs_off_bat: Mapped[int] = mapped_column(Integer, nullable=False)
    extras: Mapped[int] = mapped_column(Integer, nullable=False)
    extra_type: Mapped[str | None] = mapped_column(String(16))
    total_runs: Mapped[int] = mapped_column(Integer, nullable=False)
    is_legal: Mapped[bool] = mapped_column(Boolean, nullable=False)
    is_wicket: Mapped[bool] = mapped_column(Boolean, nullable=False)
    wicket_type: Mapped[str | None] = mapped_column(String(32))
    innings_runs: Mapped[int] = mapped_column(Integer, nullable=False)
    innings_wickets: Mapped[int] = mapped_column(Integer, nullable=False)
    legal_balls: Mapped[int] = mapped_column(Integer, nullable=False)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    @property
    def overs(self) -> str:
        return f"{self.legal_balls // 6}.{self.legal_balls % 6}"

    @property
    def run_rate(self) -> float | None:
        return round(self.innings_runs * 6 / self.legal_balls, 2) if self.legal_balls else None

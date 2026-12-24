from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Prediction(Base):
    __tablename__ = "predictions"
    __table_args__ = (
        UniqueConstraint("match_id", "user_id", "innings", "over_number", name="uq_prediction_fan_over"),
        CheckConstraint("innings > 0 AND over_number BETWEEN 0 AND 19", name="ck_prediction_position"),
        CheckConstraint("bucket IN ('0-5', '6-10', '11+')", name="ck_prediction_bucket"),
        CheckConstraint("status IN ('pending', 'scored', 'void')", name="ck_prediction_status"),
        CheckConstraint("points IS NULL OR points IN (0, 3, 10)", name="ck_prediction_points"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    match_id: Mapped[str] = mapped_column(ForeignKey("matches.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    innings: Mapped[int] = mapped_column(Integer)
    over_number: Mapped[int] = mapped_column(Integer)
    bucket: Mapped[str] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending")
    points: Mapped[int | None] = mapped_column(Integer)
    actual_bucket: Mapped[str | None] = mapped_column(String(8))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OverResult(Base):
    __tablename__ = "over_results"
    __table_args__ = (
        UniqueConstraint("match_id", "innings", "over_number", name="uq_result_over"),
        CheckConstraint("innings > 0 AND over_number BETWEEN 0 AND 19", name="ck_result_position"),
        CheckConstraint("runs >= 0", name="ck_result_runs"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    match_id: Mapped[str] = mapped_column(ForeignKey("matches.id"), index=True)
    innings: Mapped[int] = mapped_column(Integer)
    over_number: Mapped[int] = mapped_column(Integer)
    runs: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

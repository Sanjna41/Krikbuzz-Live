from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Integer, JSON, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class InningsSummary(Base):
    __tablename__ = "innings_summaries"
    __table_args__ = (
        CheckConstraint("innings > 0", name="ck_summary_innings"),
        CheckConstraint("status IN ('ready', 'fallback', 'insufficient')", name="ck_summary_status"),
        CheckConstraint("attempts > 0", name="ck_summary_attempts"),
    )

    match_id: Mapped[str] = mapped_column(ForeignKey("matches.id"), primary_key=True)
    innings: Mapped[int] = mapped_column(Integer, primary_key=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    statistics: Mapped[dict] = mapped_column(JSON, nullable=False)
    highlights: Mapped[list] = mapped_column(JSON, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    source_version: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")


class InningsHistoryVersion(Base):
    """Monotonic, transactionally maintained watermark for delivery mutations."""
    __tablename__ = "innings_history_versions"
    __table_args__ = (CheckConstraint("innings > 0 AND version > 0", name="ck_history_version_positive"),)

    match_id: Mapped[str] = mapped_column(ForeignKey("matches.id"), primary_key=True)
    innings: Mapped[int] = mapped_column(Integer, primary_key=True)
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="1")


class InningsSummaryClaim(Base):
    __tablename__ = "innings_summary_claims"
    __table_args__ = (CheckConstraint("innings > 0", name="ck_summary_claim_innings"),)

    match_id: Mapped[str] = mapped_column(ForeignKey("matches.id"), primary_key=True)
    innings: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner: Mapped[str] = mapped_column(String(36), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

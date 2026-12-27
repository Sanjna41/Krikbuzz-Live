from datetime import datetime

from sqlalchemy import (Boolean, CheckConstraint, DateTime, ForeignKey,
                        ForeignKeyConstraint, Index, Integer, String,
                        UniqueConstraint, func)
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
        ForeignKeyConstraint(["match_id", "striker_id"],
                             ["match_players.match_id", "match_players.player_id"],
                             name="fk_balls_striker_match_player"),
        ForeignKeyConstraint(["match_id", "non_striker_id"],
                             ["match_players.match_id", "match_players.player_id"],
                             name="fk_balls_non_striker_match_player"),
        ForeignKeyConstraint(["match_id", "bowler_id"],
                             ["match_players.match_id", "match_players.player_id"],
                             name="fk_balls_bowler_match_player"),
        ForeignKeyConstraint(["match_id", "dismissed_player_id"],
                             ["match_players.match_id", "match_players.player_id"],
                             name="fk_balls_dismissed_match_player"),
        CheckConstraint(
            "(striker_id IS NULL AND non_striker_id IS NULL) OR "
            "(striker_id IS NOT NULL AND non_striker_id IS NOT NULL AND striker_id <> non_striker_id)",
            name="ck_balls_batting_pair",
        ),
        CheckConstraint(
            "(striker_id IS NULL AND batter_faced IS NULL) OR "
            "(striker_id IS NOT NULL AND batter_faced IS NOT NULL)",
            name="ck_balls_batter_faced_attribution",
        ),
        CheckConstraint(
            "(bowler_id IS NULL AND bowler_credited_wicket IS NULL) OR "
            "(bowler_id IS NOT NULL AND bowler_credited_wicket IS NOT NULL)",
            name="ck_balls_bowler_wicket_attribution",
        ),
        CheckConstraint(
            "dismissed_player_id IS NULL OR "
            "(is_wicket AND striker_id IS NOT NULL AND non_striker_id IS NOT NULL AND "
            "(dismissed_player_id = striker_id OR dismissed_player_id = non_striker_id))",
            name="ck_balls_dismissed_player",
        ),
        CheckConstraint("bowler_credited_wicket IS NOT TRUE OR is_wicket",
                        name="ck_balls_credited_wicket_is_wicket"),
        CheckConstraint("striker_id IS NULL OR NOT is_wicket OR dismissed_player_id IS NOT NULL",
                        name="ck_balls_known_wicket_dismissal"),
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
    striker_id: Mapped[str | None] = mapped_column(String(64))
    non_striker_id: Mapped[str | None] = mapped_column(String(64))
    bowler_id: Mapped[str | None] = mapped_column(String(64))
    dismissed_player_id: Mapped[str | None] = mapped_column(String(64))
    batter_faced: Mapped[bool | None] = mapped_column(Boolean)
    bowler_credited_wicket: Mapped[bool | None] = mapped_column(Boolean)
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

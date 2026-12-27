
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Match(Base):
    __tablename__ = "matches"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    team_a: Mapped[str] = mapped_column(String(100))
    team_b: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(24), default="scheduled")
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    simulation_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now()
    )


class User(Base):
    __tablename__ = "users"

    __table_args__ = (
        CheckConstraint(
            "role IN ('fan', 'admin')",
            name="check_user_role"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    email: Mapped[str] = mapped_column(
        String(255),
        unique=True,
        index=True,
        nullable=False
    )
    password_hash: Mapped[str] = mapped_column(
        String(255),
        nullable=False
    )
    role: Mapped[str] = mapped_column(
        String(16),
        default="fan",
        server_default="fan",
        nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False
    )


class Team(Base):
    """A stable team identity; fictional demo teams are explicitly labelled."""

    __tablename__ = "teams"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    is_fictional: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False,
                                               server_default="false")


class Player(Base):
    """A stable player identity belonging to one team."""

    __tablename__ = "players"
    __table_args__ = (
        UniqueConstraint("team_id", "name", name="uq_players_team_name"),
        UniqueConstraint("team_id", "id", name="uq_players_team_id"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    team_id: Mapped[str] = mapped_column(ForeignKey("teams.id", ondelete="RESTRICT"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    is_fictional: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False,
                                               server_default="false")


class MatchPlayer(Base):
    """Roster membership and batting/bowling order for a particular match."""

    __tablename__ = "match_players"
    __table_args__ = (
        UniqueConstraint("match_id", "player_id", name="uq_match_players_match_player"),
        ForeignKeyConstraint(["team_id", "player_id"], ["players.team_id", "players.id"],
                             name="fk_match_players_team_player"),
        UniqueConstraint("match_id", "side", "batting_order", name="uq_match_players_batting_order"),
        UniqueConstraint("match_id", "side", "bowling_order", name="uq_match_players_bowling_order"),
        CheckConstraint("side IN ('team_a', 'team_b')", name="ck_match_players_side"),
        CheckConstraint("batting_order IS NULL OR batting_order BETWEEN 1 AND 11",
                        name="ck_match_players_batting_order"),
        CheckConstraint("bowling_order IS NULL OR bowling_order BETWEEN 1 AND 11",
                        name="ck_match_players_bowling_order"),
    )

    id: Mapped[str] = mapped_column(String(96), primary_key=True)
    match_id: Mapped[str] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), nullable=False)
    team_id: Mapped[str] = mapped_column(ForeignKey("teams.id", ondelete="RESTRICT"), nullable=False)
    player_id: Mapped[str] = mapped_column(ForeignKey("players.id", ondelete="RESTRICT"), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    batting_order: Mapped[int | None] = mapped_column(Integer)
    bowling_order: Mapped[int | None] = mapped_column(Integer)

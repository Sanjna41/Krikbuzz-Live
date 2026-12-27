"""Cricket attribution and database-backed player-statistic calculations."""
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ball_models import Ball
from app.models import MatchPlayer, Player


BOWLER_CREDITED_DISMISSALS = frozenset({
    "bowled", "caught", "lbw", "stumped", "hit_wicket", "caught_and_bowled",
})


def delivery_counts_as_faced(extra_type: str | None) -> bool:
    """Wides are not faced balls; no-balls are faced balls."""
    return extra_type != "wide"


def bowler_gets_wicket_credit(wicket_type: str | None) -> bool:
    return wicket_type in BOWLER_CREDITED_DISMISSALS


def running_runs_for_rotation(runs_off_bat: int, extras: int, extra_type: str | None) -> int:
    """Return completed runs that change ends, excluding the penalty run."""
    penalty = 1 if extra_type in ("wide", "no_ball") else 0
    return runs_off_bat + max(0, extras - penalty)


def _ordered_player_ids(db: Session, match_id: str, side: str, order_field: str) -> list[str]:
    order_column = getattr(MatchPlayer, order_field)
    return list(db.scalars(
        select(MatchPlayer.player_id)
        .where(MatchPlayer.match_id == match_id,
               MatchPlayer.side == side,
               order_column.is_not(None))
        .order_by(order_column)
    ))


def batting_order(db: Session, match_id: str, innings: int) -> list[str]:
    return _ordered_player_ids(db, match_id, "team_a" if innings % 2 else "team_b", "batting_order")


def bowling_order(db: Session, match_id: str, innings: int) -> list[str]:
    return _ordered_player_ids(db, match_id, "team_b" if innings % 2 else "team_a", "bowling_order")


def starting_pair(order: list[str]) -> tuple[str, str] | None:
    return (order[0], order[1]) if len(order) >= 2 else None


def bowler_for_over(order: list[str], over_number: int) -> str | None:
    # The fictional roster cycles through its first five bowlers, one per over.
    candidates = order[:5]
    return candidates[over_number % len(candidates)] if candidates else None


def _after_delivery(pair: tuple[str, str], ball: Ball, order: list[str],
                    dismissed: set[str]) -> tuple[str, str] | None:
    striker, non_striker = pair
    if ball.is_wicket:
        out = ball.dismissed_player_id
        if out not in pair:
            return None
        dismissed.add(out)
        incoming = next((player_id for player_id in order
                         if player_id not in dismissed and player_id not in pair), None)
        if incoming is None:
            return None
        if out == striker:
            striker = incoming
        else:
            non_striker = incoming
    rotation_runs = running_runs_for_rotation(ball.runs_off_bat, ball.extras, ball.extra_type)
    if rotation_runs % 2:
        striker, non_striker = non_striker, striker
    if ball.is_legal and ball.legal_balls % 6 == 0:
        striker, non_striker = non_striker, striker
    return striker, non_striker


def pair_after_innings_history(db: Session, match_id: str, innings: int,
                               order: list[str]) -> tuple[str, str] | None:
    """Rebuild the current pair; fail closed if any part of this innings is legacy/unattributed."""
    balls = list(db.scalars(select(Ball).where(
        Ball.match_id == match_id, Ball.innings == innings).order_by(Ball.seq)))
    if not balls:
        return None
    if any(ball.striker_id is None or ball.non_striker_id is None
           or ball.batter_faced is None or ball.bowler_id is None
           or ball.bowler_credited_wicket is None for ball in balls):
        return None
    pair = (balls[0].striker_id, balls[0].non_striker_id)
    if pair[0] not in order or pair[1] not in order:
        return None
    dismissed: set[str] = set()
    for ball in balls:
        if (ball.striker_id, ball.non_striker_id) != pair:
            return None
        after = _after_delivery(pair, ball, order, dismissed)
        if after is None:
            return None
        pair = after
    return pair


def top_scorer(db: Session, match_id: str, innings: int) -> tuple[str, int] | None:
    row = db.execute(
        select(Player.name, func.sum(Ball.runs_off_bat).label("runs"))
        .join(MatchPlayer, MatchPlayer.player_id == Ball.striker_id)
        .join(Player, Player.id == MatchPlayer.player_id)
        .where(Ball.match_id == match_id, Ball.innings == innings,
               Ball.striker_id.is_not(None), MatchPlayer.match_id == match_id)
        .group_by(Player.id, Player.name)
        .order_by(func.sum(Ball.runs_off_bat).desc(), Player.name.asc())
        .limit(1)
    ).first()
    return (row.name, int(row.runs)) if row else None


def top_wicket_taker(db: Session, match_id: str, innings: int) -> tuple[str, int] | None:
    row = db.execute(
        select(Player.name, func.count(Ball.id).label("wickets"))
        .join(MatchPlayer, MatchPlayer.player_id == Ball.bowler_id)
        .join(Player, Player.id == MatchPlayer.player_id)
        .where(Ball.match_id == match_id, Ball.innings == innings,
               Ball.bowler_id.is_not(None), Ball.bowler_credited_wicket.is_(True),
               MatchPlayer.match_id == match_id)
        .group_by(Player.id, Player.name)
        .order_by(func.count(Ball.id).desc(), Player.name.asc())
        .limit(1)
    ).first()
    return (row.name, int(row.wickets)) if row else None


def player_strike_rate(db: Session, match_id: str, innings: int,
                       player_id: str) -> tuple[str, int, int, float] | None:
    row = db.execute(
        select(Player.name,
               func.coalesce(func.sum(Ball.runs_off_bat), 0).label("runs"),
               func.count(Ball.id).filter(Ball.batter_faced.is_(True)).label("balls"))
        .join(MatchPlayer, MatchPlayer.player_id == Ball.striker_id)
        .join(Player, Player.id == MatchPlayer.player_id)
        .where(Ball.match_id == match_id, Ball.innings == innings,
               Ball.striker_id == player_id, Ball.batter_faced.is_not(None),
               MatchPlayer.match_id == match_id)
        .group_by(Player.id, Player.name)
    ).first()
    if row is None or not row.balls:
        return None
    return row.name, int(row.runs), int(row.balls), round(int(row.runs) * 100 / int(row.balls), 2)


def partnership(db: Session, match_id: str, innings: int,
                pair: tuple[str, str]) -> tuple[str, str, int, int] | None:
    balls = list(db.scalars(select(Ball).where(
        Ball.match_id == match_id, Ball.innings == innings).order_by(Ball.seq)))
    last_wicket = max((index for index, ball in enumerate(balls) if ball.is_wicket), default=-1)
    partnership_balls = balls[last_wicket + 1:]
    names = dict(db.execute(select(Player.id, Player.name).where(
        Player.id.in_(pair))).all())
    if len(names) != 2:
        return None
    runs = sum(ball.total_runs for ball in partnership_balls)
    faced = sum(1 for ball in partnership_balls if ball.batter_faced is True)
    return names[pair[0]], names[pair[1]], runs, faced

"""Ground AI wording in a finite set of statements derived from stored balls."""
import json
import re

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import ai_service
from app.ball_models import Ball
from app.player_statistics import (pair_after_innings_history, partnership,
                                   player_strike_rate, top_scorer,
                                   top_wicket_taker, batting_order)


def commentary_options(ball: Ball) -> list[str]:
    if ball.is_wicket:
        event = "A wicket falls"
    elif ball.runs_off_bat == 6:
        event = "A six"
    elif ball.runs_off_bat == 4:
        event = "A boundary"
    elif ball.total_runs == 0:
        event = "A dot ball"
    else:
        event = "Runs added"
    extras = {
        "wide": "wide", "no_ball": "no-ball", "bye": "bye", "leg_bye": "leg bye",
    }.get(ball.extra_type)
    detail = f" including {ball.extras} {extras} extras" if extras else ""
    first = f"{event}. {ball.total_runs} runs{detail} from the delivery."
    second = f"{ball.total_runs} runs from the delivery{detail}. {event}."
    return list(dict.fromkeys((first, second)))


def generate_commentary(ball: Ball) -> str:
    options = commentary_options(ball)
    facts = json.dumps({
        "innings": ball.innings, "over": ball.over_number, "ball": ball.ball_number,
        "runs_off_bat": ball.runs_off_bat, "extras": ball.extras,
        "extra_type": ball.extra_type, "total_runs": ball.total_runs,
        "is_wicket": ball.is_wicket,
    })
    return ai_service.select_wording("Choose the clearest supplied commentary wording for these facts.",
                                     facts, options, total_timeout=25, purpose="commentary")


# Only complete, known factual questions take the local fast path. Other
# wording keeps the existing Gemini topic classification when it is available.
_LOCAL_QUESTIONS = {
    "score": ("what is the score", "what is the current score", "current score", "score"),
    "wickets": ("how many wickets have fallen", "how many wickets are down", "current wickets"),
    "overs": ("what is the current over", "what are the current overs", "current over"),
    "run_rate": ("what is the current run rate", "what is the run rate", "current run rate"),
    "extras": ("how many extras have been scored", "current extras"),
    "last_ball": ("what happened on the last ball", "what was scored on the last ball"),
    "top_scorer": ("who is the top scorer", "who is top scorer", "top scorer",
                   "who scored the most runs", "who is the highest scorer", "highest scorer"),
    "top_wicket_taker": ("who is the top wicket taker", "who is top wicket taker",
                         "who is the top wicket-taker", "top wicket taker", "top wicket-taker",
                         "highest wicket taker", "who took the most wickets"),
    "strike_rate": ("what is the batter strike rate", "what is the current batter strike rate",
                    "what is the batter's strike rate", "what is the current batter's strike rate",
                    "what is the striker strike rate", "current strike rate", "strike rate"),
    "partnership": ("what is the current partnership", "current partnership",
                    "how many runs is the current partnership", "who is in the current partnership"),
    "unavailable": ("who is batting currently", "who is batting", "who is the current batter",
                    "which team is batting", "which team is batting currently"),
}
_UNAVAILABLE = "That statistic is not available from the stored delivery data."


def _normalize_question(question: str) -> str:
    return " ".join(question.casefold().split()).removesuffix("?").removesuffix(".").strip()


def _local_topic(question: str) -> str | None:
    normalized = _normalize_question(question)
    for topic, phrases in _LOCAL_QUESTIONS.items():
        if normalized in phrases:
            return topic
    # Recognize a few polite variants locally. Full matching
    # avoids interpreting a fragment of an unrelated or compound question.
    for prefix in ("can you tell me ", "please tell me ", "tell me "):
        if normalized.startswith(prefix):
            remainder = normalized[len(prefix):].removeprefix("the ")
            for topic, phrases in _LOCAL_QUESTIONS.items():
                if remainder in phrases:
                    return topic
    match = re.fullmatch(r"(?:please )?give me (?:the )?(current score|current run rate)", normalized)
    if match:
        return "score" if match.group(1) == "current score" else "run_rate"
    return None


def answer_match(db: Session, match_id: str, question: str) -> str:
    """Only render facts supported by the stored delivery snapshots."""
    last = db.scalar(select(Ball).where(Ball.match_id == match_id).order_by(Ball.seq.desc()).limit(1))
    if last is None:
        return "No deliveries have been recorded for this match yet."
    topic = _local_topic(question)
    if topic is None:
        try:
            topic = ai_service.question_topic(question)
        except HTTPException:
            # No reliable local interpretation is available for this question.
            return _UNAVAILABLE
    if topic == "unavailable":
        return _UNAVAILABLE
    if topic == "score":
        options = [f"Innings {last.innings} is {last.innings_runs}/{last.innings_wickets} after {last.overs} overs.",
                   f"After {last.overs} overs, innings {last.innings} stands at {last.innings_runs}/{last.innings_wickets}."]
    elif topic == "overs":
        completed, into_over = divmod(last.legal_balls, 6)
        over_unit = "over" if completed == 1 else "overs"
        if into_over:
            delivery_unit = "delivery" if into_over == 1 else "deliveries"
            options = [
                f"Innings {last.innings} is {into_over} legal {delivery_unit} into over {completed + 1}.",
                f"Innings {last.innings} has completed {completed} {over_unit}, with "
                f"{into_over} legal {delivery_unit} in over {completed + 1}.",
            ]
        else:
            options = [f"Innings {last.innings} has completed {completed} {over_unit}.",
                       f"{completed} {over_unit} completed in innings {last.innings}."]
    elif topic == "wickets":
        options = [f"Innings {last.innings} has lost {last.innings_wickets} wickets.",
                   f"There are {last.innings_wickets} wickets lost in innings {last.innings}."]
    elif topic == "run_rate":
        if last.run_rate is None:
            return "Run rate is unavailable until a legal delivery is recorded."
        options = [f"The current run rate is {last.run_rate:.2f}.",
                   f"Innings {last.innings} has a run rate of {last.run_rate:.2f}."]
    elif topic == "extras":
        extras = db.scalar(select(func.coalesce(func.sum(Ball.extras), 0)).where(
            Ball.match_id == match_id, Ball.innings == last.innings))
        options = [f"Innings {last.innings} has {extras} extras.",
                   f"The recorded extras in innings {last.innings} total {extras}."]
    elif topic == "last_ball":
        suffix = " and was a wicket." if last.is_wicket else "."
        extra_units = {"wide": ("wide", "wides"), "no_ball": ("no-ball", "no-balls"),
                       "bye": ("bye", "byes"), "leg_bye": ("leg bye", "leg byes")}
        if last.extra_type in extra_units and last.extras:
            unit = extra_units[last.extra_type][int(last.extras != 1)]
            run_unit = "run" if last.total_runs == 1 else "runs"
            wicket = " It was also a wicket." if last.is_wicket else ""
            options = [
                f"The last delivery recorded {last.total_runs} {run_unit}, including {last.extras} {unit}." + wicket,
                f"On the last delivery, {last.extras} {unit} contributed to {last.total_runs} {run_unit}." + wicket,
            ]
        else:
            options = [f"The last delivery scored {last.total_runs} runs" + suffix,
                       f"There were {last.total_runs} runs on the last delivery" + suffix]
    elif topic in {"top_scorer", "top_wicket_taker", "strike_rate", "partnership"}:
        innings_balls = list(db.scalars(select(Ball).where(
            Ball.match_id == match_id, Ball.innings == last.innings).order_by(Ball.seq)))
        if not innings_balls or any(
            ball.striker_id is None or ball.non_striker_id is None or ball.bowler_id is None
            or ball.batter_faced is None or ball.bowler_credited_wicket is None
            for ball in innings_balls
        ):
            return _UNAVAILABLE
        if topic == "top_scorer":
            result = top_scorer(db, match_id, last.innings)
            if result is None:
                return "No batter runs are recorded for this innings."
            name, runs = result
            return f"{name} is the top scorer in innings {last.innings} with {runs} runs."
        if topic == "top_wicket_taker":
            result = top_wicket_taker(db, match_id, last.innings)
            if result is None:
                return f"No bowler-credited wickets are recorded in innings {last.innings}."
            name, wickets = result
            unit = "wicket" if wickets == 1 else "wickets"
            return f"{name} is the top wicket-taker in innings {last.innings} with {wickets} {unit}."
        if last.innings_wickets >= 10 or last.legal_balls >= 120:
            return f"There is no current batting partnership because innings {last.innings} is complete."
        order = batting_order(db, match_id, last.innings)
        pair = pair_after_innings_history(db, match_id, last.innings, order)
        if pair is None:
            return _UNAVAILABLE
        if topic == "strike_rate":
            result = player_strike_rate(db, match_id, last.innings, pair[0])
            if result is None:
                return "The current striker has no faced balls recorded for a strike rate."
            name, runs, faced, rate = result
            return f"{name}'s strike rate is {rate:.2f} ({runs} runs from {faced} balls)."
        result = partnership(db, match_id, last.innings, pair)
        if result is None:
            return _UNAVAILABLE
        striker_name, non_striker_name, runs, faced = result
        return (f"The current partnership is {striker_name} and {non_striker_name}: "
                f"{runs} runs from {faced} faced balls.")
    else:
        return "That statistic is not available from the stored delivery data."
    if _local_topic(question) == topic:
        return options[0]
    try:
        wording = ai_service.select_wording("Choose the clearest supplied answer. All options are verified facts.",
                                            json.dumps({"topic": topic, "verified_answers": options}), options,
                                            purpose="ask")
        return wording if wording in options else options[0]
    except HTTPException:
        # A wording failure cannot change the verified answer.
        return options[0]

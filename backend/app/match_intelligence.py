"""Ground AI wording in a finite set of statements derived from stored balls."""
import json

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import ai_service
from app.ball_models import Ball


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


def answer_match(db: Session, match_id: str, question: str) -> str:
    """Only render facts supported by the stored delivery snapshots."""
    last = db.scalar(select(Ball).where(Ball.match_id == match_id).order_by(Ball.seq.desc()).limit(1))
    if last is None:
        return "No deliveries have been recorded for this match yet."
    topic = ai_service.question_topic(question)
    if topic == "score":
        options = [f"Innings {last.innings} is {last.innings_runs}/{last.innings_wickets} after {last.overs} overs.",
                   f"After {last.overs} overs, innings {last.innings} stands at {last.innings_runs}/{last.innings_wickets}."]
    elif topic == "overs":
        options = [f"Innings {last.innings} has completed {last.overs} overs.",
                   f"The stored over count for innings {last.innings} is {last.overs}."]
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
        options = [f"The last delivery scored {last.total_runs} runs" + suffix,
                   f"There were {last.total_runs} runs on the last delivery" + suffix]
    else:
        return "That statistic is not available from the stored delivery data."
    try:
        wording = ai_service.select_wording("Choose the clearest supplied answer. All options are verified facts.",
                                            json.dumps({"topic": topic, "verified_answers": options}), options,
                                            purpose="ask")
        return wording if wording in options else options[0]
    except HTTPException:
        # A wording failure cannot change the verified answer.
        return options[0]

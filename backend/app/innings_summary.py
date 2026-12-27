"""Build factual innings insights from stored deliveries; AI selects verified wording."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from itertools import combinations
from math import ceil
from statistics import median
from uuid import uuid4
import json
import logging

from fastapi import HTTPException
from sqlalchemy import and_, exists, func, literal, or_, select, true, tuple_
from sqlalchemy.orm import aliased
from sqlalchemy.dialects.postgresql import insert

from app import ai_service, ai_budget
from app.ball_models import Ball
from app.database import bound_transaction
from app.innings_summary_models import (InningsHistoryVersion, InningsSummary,
                                        InningsSummaryClaim)
from app.models import Match
from app.worker_observability import safe_error_category

log = logging.getLogger(__name__)
CLAIM_SECONDS = 120


def incomplete_history(row):
    """An insufficient result with no verified statistics is recoverable.

    Valid but unremarkable innings retain their verified statistics, and are
    permanently insufficient under the current candidate rules. Reconciliation
    retries recoverable rows only after their source watermark changes.
    """
    return row.status == "insufficient" and not row.statistics


def summary_due(row, now, source_version=0):
    if row is None:
        return True
    if row.source_version != source_version:
        return True
    if row.status == "fallback":
        return row.next_attempt_at is None or row.next_attempt_at <= now
    return False


def _source_version(db, match_id, innings):
    return db.scalar(select(InningsHistoryVersion.version).where(
        InningsHistoryVersion.match_id == match_id,
        InningsHistoryVersion.innings == innings,
    )) or 0


def _history_boundaries_complete(db, match_id, innings, balls):
    """A later/earlier innings must meet this innings at adjacent match seqs."""
    if not balls:
        return False
    previous = db.scalar(select(func.max(Ball.seq)).where(
        Ball.match_id == match_id, Ball.innings < innings))
    following = db.scalar(select(func.min(Ball.seq)).where(
        Ball.match_id == match_id, Ball.innings > innings))
    first_is_contiguous = balls[0].seq == (1 if previous is None else previous + 1)
    last_is_contiguous = following is None or balls[-1].seq + 1 == following
    return first_is_contiguous and last_is_contiguous


def _history_completion_proven(db, match_id, innings, balls):
    """Prove a final delivery boundary without trusting match status alone.

    A short innings is verifiable when all ten wickets fell or another innings
    begins immediately in match sequence. A terminal match status establishes
    that play ended, but this schema has no target or terminal sequence with
    which to prove a short final innings' delivery history is complete.
    """
    if not balls:
        return False
    final = balls[-1]
    if final.legal_balls >= 120 or final.innings_wickets >= 10:
        return True
    following = db.scalar(select(func.min(Ball.seq)).where(
        Ball.match_id == match_id, Ball.innings > innings)) is not None
    if following:
        return True

    # Match.status alone is only an end-of-match marker. The existing trusted
    # chase rule additionally requires innings two to exceed innings one's
    # persisted final score. Require the first score-crossing delivery to be
    # the final stored delivery so a missing suffix cannot be hidden by a
    # later, internally consistent but impossible post-win tail.
    status = db.scalar(select(Match.status).where(Match.id == match_id))
    if innings != 2 or (status or "").lower() not in ("completed", "finished"):
        return False
    first_score = db.scalar(select(Ball.innings_runs).where(
        Ball.match_id == match_id, Ball.innings == 1
    ).order_by(Ball.seq.desc()).limit(1))
    if first_score is None or final.innings_runs <= first_score:
        return False
    first_crossing = db.scalar(select(func.min(Ball.seq)).where(
        Ball.match_id == match_id, Ball.innings == 2,
        Ball.innings_runs > first_score,
    ))
    return first_crossing == final.seq


def _complete_condition(match_id, innings, legal, wickets):
    later = aliased(Ball)
    return or_(legal >= 120, wickets >= 10, Match.status.in_(("completed", "finished")),
        exists(select(1).select_from(later).where(
            later.match_id == match_id, later.innings > innings)))


def completed_innings(match_id, innings):
    """Inspect only the latest snapshot of one requested innings."""
    latest = select(Ball.match_id, Ball.innings, Ball.legal_balls, Ball.innings_wickets).where(
        Ball.match_id == match_id, Ball.innings == innings
    ).order_by(Ball.seq.desc()).limit(1).subquery()
    return select(latest.c.match_id, latest.c.innings).join(
        Match, Match.id == latest.c.match_id
    ).where(_complete_condition(latest.c.match_id, latest.c.innings,
                                latest.c.legal_balls, latest.c.innings_wickets))


def scan_innings(*, match_id=None, after=None, before=None, limit=64):
    """Seek between distinct innings keys, reading one latest snapshot per key.

    Global scans move forward by (match_id, innings). Match pages move backward
    by innings. The index skips the deliveries between successive keys.
    """
    if not 1 <= limit <= 101 or (before is not None and match_id is None):
        raise ValueError("Invalid innings scan")
    def key_order(stmt):
        return (stmt.order_by(Ball.innings.desc()) if match_id is not None else
                stmt.order_by(Ball.match_id, Ball.innings))
    anchor = select(Ball.match_id.label("match_id"), Ball.innings.label("innings"),
                    literal(1).label("depth"))
    if match_id is not None:
        anchor = anchor.where(Ball.match_id == match_id)
        if before is not None:
            anchor = anchor.where(Ball.innings < before)
    elif after is not None:
        anchor = anchor.where(tuple_(Ball.match_id, Ball.innings) > tuple_(*after))
    first = key_order(anchor).limit(1).subquery()
    keys = select(first.c.match_id, first.c.innings, first.c.depth).cte(recursive=True)
    step = select(Ball.match_id.label("match_id"), Ball.innings.label("innings"))
    if match_id is not None:
        step = step.where(Ball.match_id == match_id, Ball.innings < keys.c.innings)
    else:
        step = step.where(tuple_(Ball.match_id, Ball.innings) > tuple_(keys.c.match_id, keys.c.innings))
    next_key = key_order(step).limit(1).correlate(keys).lateral()
    keys = keys.union_all(select(next_key.c.match_id, next_key.c.innings, keys.c.depth + 1)
        .select_from(keys.join(next_key, true())).where(keys.c.depth < limit))
    latest = select(Ball.legal_balls, Ball.innings_wickets).where(
        Ball.match_id == keys.c.match_id, Ball.innings == keys.c.innings
    ).order_by(Ball.seq.desc()).limit(1).correlate(keys).lateral()
    complete = _complete_condition(keys.c.match_id, keys.c.innings,
                                   latest.c.legal_balls, latest.c.innings_wickets)
    return select(keys.c.match_id, keys.c.innings, complete.label("complete")) \
        .select_from(keys.join(latest, true()).join(Match, Match.id == keys.c.match_id)) \
        .order_by(keys.c.depth)


def _highlight_candidates(balls, innings_completed):
    """Select non-overlapping events using only complete recorded over totals."""
    overs = defaultdict(lambda: {"runs": 0, "wickets": 0, "legal": 0})
    for ball in balls:
        over = overs[ball.over_number]
        over["runs"] += ball.total_runs
        over["wickets"] += int(ball.is_wicket)
        over["legal"] += int(ball.is_legal)

    # Each proposal covers an inclusive range of zero-based overs. Lower
    # priority numbers win when two descriptions cover the same deliveries.
    proposals = []
    def add(priority, strength, start, end, text):
        proposals.append((priority, -strength, start, end, text))

    for n, over in sorted(overs.items()):
        runs, wickets = over["runs"], over["wickets"]
        if wickets >= 2:
            add(0, wickets, n, n, f"Over {n + 1} cost {runs} runs and brought {wickets} wickets.")
        previous = overs.get(n - 1)
        if previous and previous["wickets"] and wickets:
            total_wickets = previous["wickets"] + wickets
            total_runs = previous["runs"] + runs
            add(0, total_wickets, n - 1, n,
                f"Overs {n}–{n + 1} brought {total_wickets} wickets for {total_runs} runs.")

    last = balls[-1]
    final = max(overs)
    final_over = overs[final]
    if innings_completed and last.is_wicket:
        add(1, 1, final, final, f"The innings ended with a wicket in over {final + 1}.")
    elif innings_completed and final_over["runs"] >= 10:
        add(1, final_over["runs"], final, final,
            f"The closing over, {final + 1}, produced {final_over['runs']} runs.")

    full = {n: over for n, over in overs.items() if over["legal"] == 6}
    for n, over in sorted(full.items()):
        others = [v["runs"] for k, v in full.items() if k != n]
        if len(others) < 2:
            continue
        baseline = median(others)
        # Require both an absolute threshold and a substantial relative rise.
        if over["runs"] >= max(12, baseline + 4, ceil(1.5 * baseline)):
            add(2, over["runs"] - baseline, n, n,
                f"Over {n + 1} produced {over['runs']} runs.")

    # Compare adjacent two-over blocks, using only fully recorded overs.
    for n in sorted(full):
        if not all(i in full for i in range(n, n + 4)):
            continue
        first = full[n]["runs"] + full[n + 1]["runs"]
        second = full[n + 2]["runs"] + full[n + 3]["runs"]
        high, low = max(first, second), min(first, second)
        if high >= 12 and high - low >= 8 and (low == 0 or high >= 1.5 * low):
            direction = "up" if second > first else "down"
            add(3, high - low, n, n + 3,
                f"Scoring went {direction} from {first} runs in overs {n + 1}–{n + 2} "
                f"to {second} in overs {n + 3}–{n + 4}.")

    selected, occupied = [], set()
    for _, _, start, end, text in sorted(proposals):
        covered = set(range(start, end + 1))
        if occupied & covered:
            continue
        selected.append({"over": start + 1, "text": text})
        occupied.update(covered)
        if len(selected) == 6:
            break
    return selected


def verified_facts(balls, *, innings_completed=False):
    """Reject incomplete or inconsistent delivery histories."""
    if not balls:
        return {}, []
    runs = wickets = legal = 0
    previous_seq = None
    for ball in balls:
        if (previous_seq is not None and ball.seq != previous_seq + 1
                or ball.over_number != legal // 6 or ball.ball_number != legal % 6 + 1
                or ball.total_runs != ball.runs_off_bat + ball.extras):
            return {}, []
        previous_seq = ball.seq
        runs += ball.total_runs
        wickets += int(ball.is_wicket)
        legal += int(ball.is_legal)
        if (runs, wickets, legal) != (ball.innings_runs, ball.innings_wickets, ball.legal_balls):
            return {}, []
    stats = {
        "runs": runs, "wickets": wickets, "legal_balls": legal,
        "overs": str(legal // 6) + "." + str(legal % 6),
        "run_rate": round(runs * 6 / legal, 2) if legal else None,
        "bat_runs": sum(b.runs_off_bat for b in balls),
        "extras": sum(b.extras for b in balls),
        "bowling_runs": sum(b.total_runs - (b.extras if b.extra_type in ("bye", "leg_bye") else 0)
                            for b in balls),
        # These count deliveries with 4 or 6 off the bat, not confirmed boundaries.
        "fours": sum(b.runs_off_bat == 4 for b in balls),
        "sixes": sum(b.runs_off_bat == 6 for b in balls),
    }
    return stats, _highlight_candidates(balls, innings_completed)


def choose_highlights(stats, candidates, choose=None, *, before_request=None):
    """One budgeted Gemini request selects three verified, distinct statements."""
    if len(candidates) < 3:
        return candidates, "insufficient", None
    combinations_list = list(combinations(range(len(candidates)), 3))
    codes = [",".join(str(i + 1) for i in group) for group in combinations_list]
    choose = choose or ai_service.classify
    facts = json.dumps({"statistics": stats, "candidates": [
        {"id": i + 1, "text": c["text"]} for i, c in enumerate(candidates)]})
    try:
        log.info("Innings summary AI generation attempt")
        code = choose("Select the three most meaningful distinct cricket highlights from the supplied "
                      "verified candidates. Return their IDs as an allowed combination.",
                      facts, "selection", codes, total_timeout=25, purpose="summary",
                      **({"before_request": before_request} if before_request else {}))
        indices = combinations_list[codes.index(code)]
        status, retry_at = "ready", None
        log.info("Innings summary AI generation succeeded")
    except ai_budget.BudgetDeferred as exc:
        indices, status, retry_at = combinations_list[0], "fallback", exc.retry_at
        log.warning("Innings summary fallback exception=%s category=%s",
                    type(exc).__name__, safe_error_category(exc))
    except (HTTPException, ValueError) as exc:
        log.warning("Innings summary fallback exception=%s category=%s",
                    type(exc).__name__, safe_error_category(exc))
        indices, status, retry_at = combinations_list[0], "fallback", None
    result = [candidates[i] for i in indices]
    result.sort(key=lambda c: (c["over"] is None, c["over"] or 0))
    return result, status, retry_at


def _claim_summary(sessions, match_id, innings):
    """Commit an expiring claim and a factual snapshot before any AI call."""
    owner = str(uuid4())
    with sessions.begin() as db:
        bound_transaction(db)
        expires = func.clock_timestamp() + timedelta(seconds=CLAIM_SECONDS)
        statement = insert(InningsSummaryClaim).values(
            match_id=match_id, innings=innings, owner=owner, expires_at=expires)
        statement = statement.on_conflict_do_update(
            index_elements=["match_id", "innings"],
            set_={"owner": owner, "expires_at": expires},
            where=InningsSummaryClaim.expires_at <= func.clock_timestamp(),
        ).returning(InningsSummaryClaim.owner)
        if not db.execute(completed_innings(match_id, innings)).first():
            return None
        if db.scalar(statement) != owner:
            return None
        row = db.get(InningsSummary, (match_id, innings))
        source_version = _source_version(db, match_id, innings)
        now = db.scalar(select(func.clock_timestamp()))
        if not summary_due(row, now, source_version):
            db.delete(db.get(InningsSummaryClaim, (match_id, innings)))
            return None
        # Only the fields needed to verify snapshots and derive highlights.
        balls = list(db.execute(select(Ball.seq, Ball.over_number, Ball.ball_number,
            Ball.runs_off_bat, Ball.extras, Ball.extra_type, Ball.total_runs, Ball.is_legal,
            Ball.is_wicket, Ball.innings_runs, Ball.innings_wickets, Ball.legal_balls)
            .where(Ball.match_id == match_id, Ball.innings == innings).order_by(Ball.seq)))
        if (_history_boundaries_complete(db, match_id, innings, balls)
                and _history_completion_proven(db, match_id, innings, balls)):
            stats, candidates = verified_facts(balls, innings_completed=True)
        else:
            stats, candidates = {}, []
    return owner, stats, candidates, source_version


class ClaimLost(Exception):
    """The worker no longer owns a live summary claim."""


def _renew_claim(sessions, match_id, innings, owner, source_version):
    """Lock first, then compare database time and renew only a live claim."""
    with sessions.begin() as db:
        bound_transaction(db)
        claim = db.scalar(select(InningsSummaryClaim).where(
            InningsSummaryClaim.match_id == match_id, InningsSummaryClaim.innings == innings,
            InningsSummaryClaim.owner == owner,
        ).with_for_update())
        if claim is None:
            return False
        now = db.scalar(select(func.clock_timestamp()))
        if claim.expires_at <= now or _source_version(db, match_id, innings) != source_version:
            return False
        claim.expires_at = max(claim.expires_at, now + timedelta(seconds=CLAIM_SECONDS))
    return True


def _release_claim(sessions, match_id, innings, owner):
    """Release only this worker's claim after a source change or lost fence."""
    with sessions.begin() as db:
        bound_transaction(db)
        claim = db.scalar(select(InningsSummaryClaim).where(
            InningsSummaryClaim.match_id == match_id,
            InningsSummaryClaim.innings == innings,
            InningsSummaryClaim.owner == owner,
        ).with_for_update())
        if claim is not None:
            db.delete(claim)


def _save_summary(sessions, match_id, innings, owner, highlights, status, retry_at,
                  stats, source_version):
    """Fence the write with the current, unexpired claim in a short transaction."""
    with sessions.begin() as db:
        bound_transaction(db)
        claim = db.scalar(select(InningsSummaryClaim).where(
            InningsSummaryClaim.match_id == match_id, InningsSummaryClaim.innings == innings,
            InningsSummaryClaim.owner == owner,
            InningsSummaryClaim.expires_at > func.clock_timestamp(),
        ).with_for_update())
        if claim is None:
            return False
        if _source_version(db, match_id, innings) != source_version:
            db.delete(claim)
            return False
        row = db.get(InningsSummary, (match_id, innings))
        if (row and row.source_version == source_version
                and row.status != "fallback" and not incomplete_history(row)):
            db.delete(claim)
            return False
        attempts = row.attempts + 1 if row else 1
        now = db.scalar(select(func.clock_timestamp()))
        if row is None:
            row = InningsSummary(match_id=match_id, innings=innings)
            db.add(row)
        row.statistics = stats
        row.highlights = highlights
        row.status = status
        row.attempts = attempts
        row.updated_at = now
        row.source_version = source_version
        if status == "fallback":
            row.next_attempt_at = max(now + timedelta(seconds=min(3600, 60 * 2 ** min(attempts - 1, 6))),
                                      retry_at or now)
        else:
            row.next_attempt_at = None
        db.delete(claim)
    log.info("Innings summary persistence succeeded status=%s", status)
    if status == "fallback":
        log.info("Innings summary retry scheduled")
    return True


def process_summary(sessions, match_id, innings, choose=None):
    """Release all database resources before calling the budgeted provider."""
    claim = _claim_summary(sessions, match_id, innings)
    if claim is None:
        return False
    owner, stats, candidates, source_version = claim
    def renew_before_request():
        if not _renew_claim(sessions, match_id, innings, owner, source_version):
            raise ClaimLost()

    try:
        highlights, status, retry_at = choose_highlights(
            stats, candidates, choose, before_request=renew_before_request)
    except ClaimLost:
        _release_claim(sessions, match_id, innings, owner)
        return False
    return _save_summary(sessions, match_id, innings, owner, highlights, status,
                         retry_at, stats, source_version)

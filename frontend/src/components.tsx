import { useState } from "react";
import { Link } from "react-router-dom";
import { ArrowUpRight } from "lucide-react";
import type { Ball, Connection, Match } from "./types";
import { useLiveFeed } from "./useLiveFeed";
import { useCommentary } from "./useCommentary";

export function ConnectionStatus({ status }: { status: Connection }) {
  return <span className={`connection connection-${status.toLowerCase()}`} role="status">
    <span className="signal-dot" />{status}
  </span>;
}

export function LoadingState({ label = "Loading matches" }: { label?: string }) {
  return <div className="state-panel" role="status"><span className="loader" /><span>{label}…</span><span className="skeleton-line" aria-hidden="true" /></div>;
}
export function ErrorState({ message, retry }: { message: string; retry: () => void }) {
  return <div className="state-panel error-state" role="alert">
    <strong>Unable to load</strong><span>{message}</span>
    <button className="button button-secondary" onClick={retry}>Try again</button>
  </div>;
}
export function EmptyState({ title, children }: { title: string; children: string }) {
  return <div className="state-panel"><strong>{title}</strong><span>{children}</span></div>;
}

export function TeamBadge({ name, variant = 0 }: { name: string; variant?: number }) {
  const initials = name.trim().split(/\s+/).slice(0, 2).map(word => word[0]).join("").toUpperCase();
  return <span className={`team-badge badge-${variant % 2}`} aria-hidden="true">{initials}</span>;
}

export function MatchLabels({ match }: { match: Match }) {
  return <div className="match-labels">
    <span className={`status-pill status-${match.status.toLowerCase()}`}>
      <span className="signal-dot" />{match.status}
    </span>
    {match.is_demo && <span className="sim-pill">SIMULATED DEMO</span>}
  </div>;
}

export function MatchCard({ match }: { match: Match }) {
  const feed = useLiveFeed(match.id, "snapshot");
  const ball = feed.balls.at(-1);
  return <article className="match-card">
    <MatchLabels match={match} />
    <div className="card-teams">
      <div><TeamBadge name={match.team_a} /><strong>{match.team_a}</strong></div>
      <span className="versus">vs</span>
      <div><TeamBadge name={match.team_b} variant={1} /><strong>{match.team_b}</strong></div>
    </div>
    <div className="card-score">
      {feed.loading ? <span>Loading score…</span> : feed.error
        ? <button className="text-button" onClick={feed.retry}>Score unavailable · Retry</button>
        : ball ? <><strong>{ball.innings_runs}/{ball.innings_wickets}</strong>
          <span>Innings {ball.innings} · {ball.overs} overs</span></>
        : <span>Awaiting first delivery</span>}
    </div>
    <Link className="card-link" to={`/matches/${encodeURIComponent(match.id)}`}>
      View details <ArrowUpRight size={16} />
    </Link>
  </article>;
}

export function LiveScoreboard({ match, ball, connection }: {
  match: Match; ball?: Ball; connection: Connection;
}) {
  return <section className="scoreboard" aria-label="Live scoreboard">
    <div className="scoreboard-top">
      <span className="eyebrow light-eyebrow">MATCH SCOREBOARD</span>
      <ConnectionStatus status={connection} />
    </div>
    <div className="scoreboard-teams">
      <TeamBadge name={match.team_a} /><h1>{match.team_a} <span>vs</span> {match.team_b}</h1>
      <TeamBadge name={match.team_b} variant={1} />
    </div>
    <MatchLabels match={match} />
    <div className="scoreboard-numbers">
      <div className="main-score">
        <span>{ball ? `Innings ${ball.innings}` : "Innings awaiting first ball"}</span>
        <strong>{ball ? <>{ball.innings_runs}<i>/</i>{ball.innings_wickets}</> : "—"}</strong>
      </div>
      <div className="score-stat"><span>Overs</span><strong>{ball?.overs ?? "—"}</strong></div>
      <div className="score-stat"><span>Run rate</span><strong>{ball?.run_rate?.toFixed(2) ?? "—"}</strong></div>
    </div>
  </section>;
}

function deliveryLabel(ball: Ball): string {
  if (ball.is_wicket) return "WICKET";
  if (ball.extra_type === "wide") return "WIDE";
  if (ball.extra_type === "no_ball") return "NO BALL";
  if (ball.extra_type === "bye") return "Bye";
  if (ball.extra_type === "leg_bye") return "Leg bye";
  if (ball.runs_off_bat === 4) return "FOUR";
  if (ball.runs_off_bat === 6) return "SIX";
  return ball.total_runs === 0 ? "Dot ball" : `${ball.total_runs} ${ball.total_runs === 1 ? "run" : "runs"}`;
}

function ballTone(ball: Ball) {
  if (ball.is_wicket) return "wicket";
  if (!ball.is_legal || ball.extras) return "extra";
  if (ball.runs_off_bat >= 4) return "boundary";
  return "normal";
}

export function BallByBallFeed({ balls, hasOlder, olderLoading, olderError, loadOlder }: {
  balls: Ball[]; hasOlder: boolean; olderLoading: boolean; olderError: string | null; loadOlder: () => void;
}) {
  const [showAll, setShowAll] = useState(false);
  const [innings, setInnings] = useState("all");
  const inningsList = [...new Set(balls.map(b => b.innings))].reverse();
  const filtered = innings === "all" ? balls : balls.filter(b => b.innings === Number(innings));
  const visible = (showAll ? filtered : filtered.slice(-18)).slice().reverse();
  const { entries: commentary } = useCommentary(visible[0]?.match_id, visible.at(-1)?.seq, visible[0]?.seq);
  return <section className="panel feed-panel" aria-labelledby="feed-title">
    <div className="panel-heading">
      <div><span className="eyebrow">DELIVERY LOG</span><h2 id="feed-title">Ball-by-ball feed</h2></div>
      <label className="filter-label">Innings
        <select value={innings} onChange={e => { setInnings(e.target.value); setShowAll(false); }}>
          <option value="all">All innings</option>
          {inningsList.map(n => <option key={n} value={n}>Innings {n}</option>)}
        </select>
      </label>
    </div>
    {!visible.length ? <EmptyState title="No deliveries yet">The feed will appear when the first ball is stored.</EmptyState>
      : <ol className="delivery-list">
        {visible.map((ball, index) => <li key={`${ball.match_id}-${ball.seq}`}
          className={`delivery-row ${index === 0 && ball.seq === balls.at(-1)?.seq ? "latest" : ""}`}>
          <span className={`ball-chip tone-${ballTone(ball)}`}>
            {ball.is_wicket ? "W" : ball.extra_type === "wide" ? "Wd" :
              ball.extra_type === "no_ball" ? "Nb" : ball.total_runs}
          </span>
          <div className="delivery-info"><strong>{deliveryLabel(ball)}</strong>
            <span>Innings {ball.innings} · Over {ball.over_number}.{ball.ball_number}
              {ball.extras ? ` · ${ball.extras} ${ball.extras === 1 ? "extra" : "extras"}` : ""}
              {ball.wicket_type ? ` · ${ball.wicket_type}` : ""}</span>
            {commentary.get(ball.seq)?.innings === ball.innings &&
              <span>{commentary.get(ball.seq)?.source === "ai" ? "AI commentary" : "Match commentary"} · {commentary.get(ball.seq)?.text}</span>}
          </div>
          {index === 0 && ball.seq === balls.at(-1)?.seq && <span className="latest-label">LATEST</span>}
        </li>)}
      </ol>}
    {filtered.length > 18 && <button className="button button-secondary history-button"
      onClick={() => setShowAll(!showAll)}>{showAll ? "Show recent deliveries" : "Show full score history"}</button>}
    {hasOlder && <button className="button button-secondary history-button" disabled={olderLoading}
      onClick={() => { setShowAll(true); setInnings("all"); loadOlder(); }}>
      {olderLoading ? "Loading earlier deliveries…" : "Load earlier deliveries"}
    </button>}
    {olderError && <p role="alert" className="muted">{olderError}</p>}
  </section>;
}

export function RecentOvers({ balls }: { balls: Ball[] }) {
  const latestInnings = balls.at(-1)?.innings;
  const groups = new Map<number, Ball[]>();
  balls.filter(b => b.innings === latestInnings).forEach(b => {
    groups.set(b.over_number, [...(groups.get(b.over_number) ?? []), b]);
  });
  const recent = [...groups.entries()].slice(-5).reverse();
  return <section className="panel overs-panel" aria-labelledby="overs-title">
    <span className="eyebrow">AT A GLANCE</span><h2 id="overs-title">Recent overs</h2>
    {!recent.length ? <p className="muted">No overs recorded yet.</p> : recent.map(([over, deliveries]) =>
      <div className="over-row" key={over}>
        <span className="over-number">Over {over + 1}</span>
        <div className="over-chips">{deliveries.map(b => <span key={b.seq}
          title={deliveryLabel(b)} className={`mini-chip tone-${ballTone(b)}`}>
          {b.is_wicket ? "W" : b.extra_type === "wide" ? "Wd" : b.extra_type === "no_ball" ? "Nb" : b.total_runs}
        </span>)}</div>
      </div>)}
  </section>;
}

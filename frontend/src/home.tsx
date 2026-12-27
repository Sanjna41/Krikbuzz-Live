import { useState } from "react";
import { Link } from "react-router-dom";
import {
  Activity, ArrowRight, ArrowUpRight, BarChart3, CirclePlay, Crosshair,
  MessageCircle, Radio, Sparkles, Target, Trophy, Zap,
} from "lucide-react";
import { EmptyState, ErrorState, LoadingState, MatchCard, MatchLabels, TeamBadge } from "./components";
import { StadiumArt } from "./layout";
import { useLiveFeed } from "./useLiveFeed";
import { InningsSummaryPanel } from "./inningsSummary";
import { useRecentCommentary } from "./useCommentary";
import type { Ball, Match } from "./types";
import { SportScoreMatchHub } from "./sportScoreViews";

export interface MatchData {
  matches: Match[]; loading: boolean; error: string | null; retry: () => void;
}

function CommentaryPanel({ match, balls, loading, error, retry }: {
  match: Match; balls: Ball[]; loading: boolean; error: string | null; retry: () => void;
}) {
  const latest = balls.at(-1);
  const commentary = useRecentCommentary(match.id, latest?.innings, latest?.seq);
  const rows = commentary.entries;
  const ballsBySeq = new Map(balls.map(ball => [ball.seq, ball]));
  return <section className="shell editorial-section" id="ai-commentary" aria-labelledby="ai-commentary-title">
    <div className="section-heading"><div><span className="eyebrow"><Sparkles size={14} /> MATCH INSIGHTS</span>
      <h2 id="ai-commentary-title">AI Commentary</h2><p className="muted">{match.team_a} vs {match.team_b} · Recent deliveries</p></div></div>
    <div className="panel feed-panel">
      {(loading || commentary.loading) && <p role="status" className="muted">Loading commentary…</p>}
      {(error || commentary.error) && <p role="alert" className="prediction-error">
        {error || commentary.error} {" "}<button className="text-button" onClick={error ? retry : commentary.retry}>Retry commentary</button>
      </p>}
      {rows.length > 0 && <ol className="delivery-list">{rows.map(entry =>
        <li className="delivery-row" key={entry.seq}><div className="delivery-info">
          <strong>Innings {entry.innings} · Delivery {entry.seq}{ballsBySeq.has(entry.seq)
            ? ` · Over ${ballsBySeq.get(entry.seq)!.over_number}.${ballsBySeq.get(entry.seq)!.ball_number}` : ""}</strong>
          <span>{entry.source === "ai" ? "AI commentary" : "Match commentary (fallback)"} · {entry.text}</span>
        </div></li>)}</ol>}
      {!loading && !commentary.loading && !error && !commentary.error && !rows.length &&
        <p className="muted">No recent commentary is available for this innings yet. {" "}
          <button className="text-button" onClick={commentary.retry}>Retry commentary</button></p>}
    </div>
  </section>;
}

function FeaturedMatch({ match, showScore }: { match: Match; showScore: boolean }) {
  const feed = useLiveFeed(match.id, "history");
  const ball = feed.balls.at(-1);
  const recent = feed.balls.slice(-6);
  return <>{showScore && <section className="featured-wrap shell" aria-labelledby="featured-title">
    <div className="featured-card">
      <div className="featured-main">
        <div className="featured-kicker"><span className="lime-dot" /> FEATURED MATCH</div>
        <div className="featured-teams">
          <TeamBadge name={match.team_a} /><h2 id="featured-title">{match.team_a} <span>vs</span> {match.team_b}</h2>
          <TeamBadge name={match.team_b} variant={1} />
        </div>
        <MatchLabels match={match} />
      </div>
      <div className="featured-score">
        <span className="metric-label">{ball ? `INNINGS ${ball.innings}` : "SCORE"}</span>
        <strong>{ball ? `${ball.innings_runs}/${ball.innings_wickets}` : "—"}</strong>
        <span>{ball ? `${ball.overs} overs · RR ${ball.run_rate?.toFixed(2) ?? "—"}` : feed.error ? "Score unavailable" : feed.loading ? "Loading score…" : "Awaiting first ball"}</span>
        {feed.error && <button className="text-button" onClick={feed.retry}>Retry score</button>}
      </div>
      <div className="featured-recent">
        <span className="metric-label">RECENT BALLS</span>
        <div className="recent-chips">{recent.length ? recent.map(b => <span key={b.seq}
          className={`mini-chip tone-${b.is_wicket ? "wicket" : !b.is_legal ? "extra" : b.runs_off_bat >= 4 ? "boundary" : "normal"}`}
          title={b.is_wicket ? "Wicket" : b.extra_type ?? `${b.total_runs} runs`}>
          {b.is_wicket ? "W" : b.extra_type === "wide" ? "Wd" : b.extra_type === "no_ball" ? "Nb" : b.total_runs}
        </span>) : <span className="muted">No balls yet</span>}</div>
      </div>
      <Link className="button button-primary" to={`/matches/${encodeURIComponent(match.id)}`}>View match <ArrowUpRight size={17} /></Link>
    </div>
  </section>}
    <CommentaryPanel match={match} balls={feed.balls} loading={feed.loading} error={feed.error} retry={feed.retry} />
    <div className="shell"><InningsSummaryPanel key={match.id} matchId={match.id} /></div>
  </>;
}

type Category = "Live" | "Upcoming" | "Completed" | "All";
function category(match: Match): Category {
  const status = match.status.toLowerCase();
  if (status === "live") return "Live";
  if (status === "scheduled" || status === "upcoming") return "Upcoming";
  if (status === "completed" || status === "finished") return "Completed";
  return "All";
}

export function MatchCentre({ data, mode = "home" }: { data: MatchData; mode?: "home" | "live" | "all" | "demo" }) {
  const [selected, setSelected] = useState<Category | null>(null);
  const available = new Set(data.matches.map(category));
  const tabs: Category[] = ["Live", "Upcoming", "Completed", "All"].filter(
    t => available.has(t as Category)
  ) as Category[];
  if (!tabs.length) tabs.push("Live");
  const active = selected && tabs.includes(selected) ? selected : tabs[0];
  const matches = data.matches.filter(m => {
    if (mode === "live") return category(m) === "Live";
    if (mode === "demo") return m.is_demo;
    if (mode === "all") return true;
    return active === "All" ? true : category(m) === active;
  });
  return <section className="shell centre-section" id="match-centre" aria-labelledby="centre-title">
    <div className="section-heading">
      <div><span className="eyebrow"><Radio size={14} /> MATCH COVERAGE</span>
        <h2 id="centre-title">{mode === "live" ? "Live Matches" : mode === "demo" ? "Simulated demo match" : mode === "all" ? "All Matches" : "The Match Centre"}</h2>
        {mode === "demo" && <p className="muted">Simulated delivery sequence, kept separate from SportScore matches.</p>}
      </div>
      {mode === "home" && <Link className="subtle-link" to="/matches">All matches <ArrowRight size={16} /></Link>}
    </div>
    {mode === "home" && !data.loading && !data.error && data.matches.length > 0 &&
      <div className="category-tabs" aria-label="Match categories">
        {tabs.map(tab => <button key={tab} aria-pressed={tab === active} onClick={() => setSelected(tab)}>{tab}</button>)}
      </div>}
    {data.loading ? <LoadingState /> : data.error ? <ErrorState message={data.error} retry={data.retry} />
      : !matches.length ? <EmptyState title="No matches available">Check back when a match is added.</EmptyState>
      : <div className="match-grid grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">{matches.map(m => <MatchCard key={m.id} match={m} />)}</div>}
  </section>;
}

const features = [
  { icon: Activity, title: "Ball-by-Ball Updates", text: "Follow every delivery as it happens.", ready: true },
  { icon: Target, title: "Smart Predictions", text: "Predict over totals and compete with fans.", ready: true },
];

function CommunityFeature({ matches }: { matches: Match[] }) {
  const [chosen, setChosen] = useState("");
  const match = matches.find(m => m.id === chosen) ??
    matches.find(m => m.status.toLowerCase() === "live") ?? matches[0];
  return <article className="feature-card">
    <span className="feature-icon"><MessageCircle size={22} strokeWidth={1.8} /></span>
    <h3>Live Fan Community</h3><p>Connect with other cricket fans.</p>
    <span className="feature-state available">Available now</span>
    {match ? <>
      <label className="match-selector">Chat match <select value={match.id} onChange={e => setChosen(e.target.value)}>
        {matches.map(m => <option key={m.id} value={m.id}>{m.team_a} vs {m.team_b}</option>)}
      </select></label>
      <Link className="subtle-link" to={`/matches/${encodeURIComponent(match.id)}#match-chat`}>Open match chat <ArrowRight size={16} /></Link>
    </> : <p>Chat will appear when a match is available.</p>}
  </article>;
}

function WhySection({ matches }: { matches: Match[] }) {
  return <section className="shell editorial-section" aria-labelledby="why-title">
    <span className="eyebrow"><Zap size={14} /> THE KRiKBUZZ EXPERIENCE</span>
    <h2 id="why-title">Why Krikbuzz Live</h2>
    <div className="feature-grid grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">{features.map(({ icon: Icon, title, text, ready }) =>
      <article className="feature-card" key={title}>
        <span className="feature-icon"><Icon size={22} strokeWidth={1.8} /></span>
        <h3>{title}</h3><p>{text}</p>
        <span className={ready ? "feature-state available" : "feature-state"}>{ready ? "Available now" : "Coming soon"}</span>
      </article>)}
      <article className="feature-card"><span className="feature-icon"><Sparkles size={22} strokeWidth={1.8} /></span>
        <h3>AI Commentary</h3><p>Read stored commentary for recent deliveries.</p>
        <a className="subtle-link" href="#ai-commentary">View commentary <ArrowRight size={16} /></a>
      </article>
      <CommunityFeature matches={matches} /></div>
  </section>;
}

function HowSection() {
  const steps = [
    { icon: Crosshair, title: "Choose your match", text: "Explore the match centre and open a scorecard." },
    { icon: BarChart3, title: "Follow every delivery", text: "Watch the score and ball feed update live." },
    { icon: Trophy, title: "Predict and compete", text: "Pick the next over's runs and follow the leaderboard." },
  ];
  return <section className="shell editorial-section how-section" aria-labelledby="how-title">
    <span className="eyebrow"><CirclePlay size={14} /> GETTING STARTED</span>
    <h2 id="how-title">How it works</h2>
    <div className="steps-grid grid grid-cols-1 md:grid-cols-3 gap-4">{steps.map(({ icon: Icon, title, text }, i) =>
      <article className="step-card" key={title}>
        <div className="step-top"><span className="step-number">0{i + 1}</span><Icon size={22} /></div>
        <h3>{title}</h3><p>{text}</p>
      </article>)}</div>
  </section>;
}

export function HomePage({ data }: { data: MatchData }) {
  const demo = data.matches.find(m => m.id === "demo" && m.is_demo);
  const featured = data.matches.find(m => m.status.toLowerCase() === "live");
  const commentaryMatch = featured ?? demo ?? data.matches[0];
  return <>
    <section className="hero-band">
      <div className="hero-art"><StadiumArt /></div>
      <div className="shell hero-content">
        <span className="hero-kicker"><span className="lime-dot" /> CRICKET MATCH CENTRE</span>
        <h1>EVERY BALL.<br />EVERY MOMENT.<br /><em>LIVE.</em></h1>
        <p>Experience cricket like never before. Follow every delivery, track every run, and stay connected to the game.</p>
        <div className="hero-actions">
          <Link className="button button-primary" to="/live">Explore Live Matches <ArrowRight size={18} /></Link>
          {demo ? <Link className="button button-secondary" to={`/matches/${encodeURIComponent(demo.id)}`}>
            <CirclePlay size={18} /> Watch the Demo</Link>
            : <button className="button button-secondary" disabled><CirclePlay size={18} /> Watch the Demo</button>}
        </div>
      </div>
    </section>
    <SportScoreMatchHub compact />
    {commentaryMatch ? <FeaturedMatch key={commentaryMatch.id} match={commentaryMatch} showScore={!!featured} />
      : <section className="shell editorial-section" id="ai-commentary" aria-labelledby="ai-commentary-title">
        <h2 id="ai-commentary-title">AI Commentary</h2><p className="muted">{data.loading ? "Waiting for match data…" : "No match commentary available yet."}</p>
      </section>}
    <MatchCentre data={data} />
    <WhySection matches={data.matches} /><HowSection />
  </>;
}

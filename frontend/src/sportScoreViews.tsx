import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ArrowUpRight, RefreshCw } from "lucide-react";
import { EmptyState, ErrorState, LoadingState } from "./components";
import { classifySportScoreMatch, getSportScoreFixtures, getSportScoreLive, getSportScoreMatch, type SportScoreCategory, type SportScoreMatch, type SportScoreResult } from "./sportScore";

const attribution = <a className="sportscore-credit" href="https://sportscore.com/" target="_blank" rel="noopener noreferrer">
  Powered by SportScore <ArrowUpRight size={13} aria-hidden="true" />
</a>;

function useLiveMatches() {
  const [result, setResult] = useState<SportScoreResult<SportScoreMatch[]> | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [refreshVersion, setRefreshVersion] = useState(0);
  useEffect(() => {
    let mounted = true;
    let pending = false;
    const load = async () => {
      if (pending || document.hidden) return;
      pending = true;
      try {
        const next = await getSportScoreLive(refreshVersion > 0);
        if (mounted) {
          setResult(next);
          setError(null);
          setLoading(false);
        }
      } catch (reason) {
        if (mounted) {
          setError(reason instanceof Error ? reason.message : "SportScore data is temporarily unavailable.");
          setLoading(false);
        }
      } finally { pending = false; }
    };
    setLoading(true);
    void load();
    const interval = window.setInterval(() => { void load(); }, 60_000);
    const online = () => { void load(); };
    document.addEventListener("visibilitychange", online);
    window.addEventListener("online", online);
    return () => {
      mounted = false;
      window.clearInterval(interval);
      document.removeEventListener("visibilitychange", online);
      window.removeEventListener("online", online);
    };
  }, [refreshVersion]);
  return { result, loading, error, retry: () => setRefreshVersion(version => version + 1) };
}

function formatTime(value: string | null): string | null {
  if (!value) return null;
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return value;
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Kolkata" }).format(date);
}

function Score({ value }: { value: string | null }) {
  return value ? <strong>{value}</strong> : <span className="score-unavailable">Score not available</span>;
}

function ProviderMatchCard({ match, featured = false }: { match: SportScoreMatch; featured?: boolean }) {
  const live = classifySportScoreMatch(match) === "live";
  const statusLabel = match.statusText ?? match.status ?? "Status unavailable";
  return <article className={`match-card sportscore-card${featured ? " sportscore-card-featured" : ""}`}>
    <div className="sportscore-card-top">
      {featured && <span className="featured-kicker">FEATURED LIVE MATCH</span>}
      <span className={`status-pill${live ? " status-live" : ""}`}>
        {live && <span className="signal-dot" />}{statusLabel}
      </span>
      {match.competition && <span className="sportscore-competition">
        {match.competitionLogo && <img src={match.competitionLogo} alt="" loading="lazy" />}{match.competition}
      </span>}
    </div>
    <div className="sportscore-teams">
      <div className="sportscore-team">
        {match.homeLogo && <img src={match.homeLogo} alt="" loading="lazy" />}
        <strong>{match.home}</strong><Score value={match.homeScore} />
      </div>
      <div className="sportscore-team">
        {match.awayLogo && <img src={match.awayLogo} alt="" loading="lazy" />}
        <strong>{match.away}</strong><Score value={match.awayScore} />
      </div>
    </div>
    <div className="sportscore-meta">
      {match.venue && <span>{match.venue}</span>}
      {formatTime(match.time) && <time dateTime={match.time ?? undefined}>{formatTime(match.time)}</time>}
      {match.coverageMlive === true && <span>Ball coverage listed by provider</span>}
      {match.providerUpdatedAt && <time dateTime={match.providerUpdatedAt}>Provider update {formatTime(match.providerUpdatedAt)}</time>}
    </div>
    {match.slug ? <Link className="card-link" to={`/cricket/${encodeURIComponent(match.slug)}`}>
      Match centre <ArrowUpRight size={16} />
    </Link> : <span className="provider-detail-unavailable">Provider detail link unavailable</span>}
  </article>;
}

type MatchSource = "live" | "fixtures";
interface CatalogMatch { match: SportScoreMatch; sources: Set<MatchSource> }

function identity(match: SportScoreMatch): string {
  if (match.slug) return `slug:${match.slug.toLowerCase()}`;
  return `teams:${match.home.toLowerCase()}|${match.away.toLowerCase()}|${match.time ?? match.competition ?? ""}`;
}

function combineMatches(live: SportScoreMatch[], fixtures: SportScoreMatch[]): CatalogMatch[] {
  const combined = new Map<string, CatalogMatch>();
  for (const [source, matches] of [["fixtures", fixtures], ["live", live]] as const) {
    for (const match of matches) {
      const key = identity(match);
      const previous = combined.get(key);
      if (!previous) {
        combined.set(key, { match, sources: new Set([source]) });
        continue;
      }
      previous.sources.add(source);
      const newer = source === "live" ? match : previous.match;
      const older = source === "live" ? previous.match : match;
      previous.match = {
        ...older, ...newer,
        homeLogo: newer.homeLogo ?? older.homeLogo,
        awayLogo: newer.awayLogo ?? older.awayLogo,
        competitionLogo: newer.competitionLogo ?? older.competitionLogo,
        homeScore: newer.homeScore ?? older.homeScore,
        awayScore: newer.awayScore ?? older.awayScore,
        status: newer.status ?? older.status,
        statusText: newer.statusText ?? older.statusText,
        resultText: newer.resultText ?? older.resultText,
        homeInnings: newer.homeInnings.length ? newer.homeInnings : older.homeInnings,
        awayInnings: newer.awayInnings.length ? newer.awayInnings : older.awayInnings,
      };
    }
  }
  return [...combined.values()];
}

function inCategory(item: CatalogMatch, category: SportScoreCategory): boolean {
  const actual = classifySportScoreMatch(item.match);
  if (category === "upcoming" || category === "results") return item.sources.has("fixtures") && actual === category;
  if (category === "live") return actual === "live";
  return actual === category;
}

function localDateValue(date = new Date()): string {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Kolkata", year: "numeric", month: "2-digit", day: "2-digit",
  }).formatToParts(date);
  const value = (type: string) => parts.find(part => part.type === type)?.value ?? "";
  return `${value("year")}-${value("month")}-${value("day")}`;
}

function useMatch(slug: string) {
  const [result, setResult] = useState<SportScoreResult<SportScoreMatch | null> | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [retryVersion, setRetryVersion] = useState(0);
  useEffect(() => {
    let mounted = true;
    setLoading(true);
    setError(null);
    void getSportScoreMatch(slug, retryVersion > 0).then(next => {
      if (mounted) { setResult(next); setLoading(false); setError(null); }
    }).catch(reason => {
      if (mounted) {
        setError(reason instanceof Error ? reason.message : "SportScore match data is unavailable.");
        setLoading(false);
      }
    });
    const interval = window.setInterval(() => {
      void getSportScoreMatch(slug, true).then(next => { if (mounted) { setResult(next); setError(null); } })
        .catch(() => { if (mounted) setError("Refresh failed; the last successful match data is shown."); });
    }, 30_000);
    return () => { mounted = false; window.clearInterval(interval); };
  }, [slug, retryVersion]);
  return { result, loading, error, retry: () => setRetryVersion(version => version + 1) };
}

function InningsTable({ team, innings }: { team: string; innings: SportScoreMatch["homeInnings"] }) {
  if (!innings.length) return null;
  return <section className="panel provider-innings">
    <h2>{team} innings</h2>
    <div className="provider-innings-list">{innings.map((entry, index) => <div className="provider-innings-row" key={`${team}-${index}`}>
      <strong>{entry.runs === null ? "Runs unavailable" : entry.runs}
        {entry.wickets === null ? "" : `/${entry.wickets}`}</strong>
      <span>{entry.overs === null ? "Overs unavailable" : `${entry.overs} overs`}</span>
      {entry.super_over && <span>Super over</span>}
    </div>)}</div>
  </section>;
}

export function SportScoreMatchPage({ slug }: { slug: string }) {
  const { result, loading, error, retry } = useMatch(slug);
  const match = result?.data;
  return <div className="shell sportscore-detail-page">
    <Link className="back-link" to="/">← Back to homepage</Link>
    {loading && !match ? <LoadingState label="Loading SportScore match" />
      : error && !match ? <ErrorState message={error} retry={retry} />
      : !match ? <EmptyState title="Match unavailable">SportScore did not return this match.</EmptyState>
      : <>
        <article className="panel provider-match-hero">
          <div className="provider-match-kicker"><span className="eyebrow">SPORTSCORE MATCH CENTRE</span>
            <span className="status-pill">{match.statusText ?? match.status ?? "Status unavailable"}</span></div>
          {match.competition && <p className="provider-competition">
            {match.competitionLogo && <img src={match.competitionLogo} alt="" />}{match.competition}
          </p>}
          <h1>{match.home} <span>vs</span> {match.away}</h1>
          <div className="provider-full-scores"><div>
            {match.homeLogo && <img src={match.homeLogo} alt="" />}
            <strong>{match.homeScore ?? "Score unavailable"}</strong><span>{match.home}</span></div>
            <span className="provider-vs">vs</span><div>
              {match.awayLogo && <img src={match.awayLogo} alt="" />}
              <strong>{match.awayScore ?? "Score unavailable"}</strong><span>{match.away}</span></div></div>
          <dl className="provider-match-facts">
            {match.venue && <div><dt>Venue</dt><dd>{match.venue}</dd></div>}
            {formatTime(match.time) && <div><dt>Match time (IST)</dt><dd>{formatTime(match.time)}</dd></div>}
            {match.resultText && <div><dt>Result</dt><dd>{match.resultText}</dd></div>}
            {match.providerUpdatedAt && <div><dt>Provider updated</dt><dd>{formatTime(match.providerUpdatedAt)}</dd></div>}
            {match.coverageMlive !== null && <div><dt>Ball coverage</dt><dd>{match.coverageMlive ? "Provider marks coverage available; delivery detail may be sparse" : "Not listed by provider"}</dd></div>}
          </dl>
          {result?.stale && <p className="sportscore-inline-error">Showing cached provider data.</p>}
          {error && <p className="sportscore-inline-error" role="status">{error}</p>}
        </article>
        <div className="provider-innings-grid">
          <InningsTable team={match.home} innings={match.homeInnings} />
          <InningsTable team={match.away} innings={match.awayInnings} />
        </div>
        {!match.homeInnings.length && !match.awayInnings.length &&
          <EmptyState title="Innings details unavailable">The provider has not supplied innings data for this match.</EmptyState>}
        <section className="panel provider-data-limit"><h2>Match data coverage</h2>
          <p>Only information returned by SportScore is shown here. Player scorecards and squads are unavailable in the match data used by this page.</p>
          <p>Ball-by-ball commentary is shown only when delivery entries are supplied for this match. No delivery entries are available in this response.</p>
          <button type="button" className="text-button sportscore-refresh" onClick={retry} aria-label="Refresh match information">
            <RefreshCw size={15} /> Refresh match information
          </button></section>
      </>}
    {attribution}
  </div>;
}

const matchTabs: { category: SportScoreCategory; label: string }[] = [
  { category: "live", label: "Live" },
  { category: "upcoming", label: "Upcoming" },
  { category: "results", label: "Results" },
  { category: "interrupted", label: "Interrupted / Delayed" },
  { category: "stumps", label: "Stumps / End of day" },
  { category: "other", label: "Other status" },
];

export function SportScoreMatchHub({ compact = false }: { compact?: boolean }) {
  const live = useLiveMatches();
  const [date, setDate] = useState(localDateValue);
  const [category, setCategory] = useState<SportScoreCategory>("live");
  const [fixtures, setFixtures] = useState<{ date: string; result: SportScoreResult<SportScoreMatch[]> } | null>(null);
  const [fixturesLoading, setFixturesLoading] = useState(true);
  const [fixturesError, setFixturesError] = useState<string | null>(null);
  const [fixtureRetry, setFixtureRetry] = useState(0);
  useEffect(() => {
    let mounted = true;
    setFixturesLoading(true);
    setFixturesError(null);
    void getSportScoreFixtures(date, fixtureRetry > 0).then(result => {
      if (mounted) { setFixtures({ date, result }); setFixturesLoading(false); }
    }).catch(error => {
      if (mounted) {
        setFixturesError(error instanceof Error ? error.message : "SportScore fixtures are unavailable.");
        setFixturesLoading(false);
      }
    });
    return () => { mounted = false; };
  }, [date, fixtureRetry]);

  const fixtureResult = fixtures?.date === date ? fixtures.result : null;
  const catalog = combineMatches(live.result?.data ?? [], fixtureResult?.data ?? []);
  const visible = catalog.filter(item => inCategory(item, category));
  const waiting = category === "live" ? live.loading && !live.result : fixturesLoading && !fixtureResult;
  const error = category === "live" ? live.error && !live.result ? live.error : null
    : (category === "upcoming" || category === "results")
      ? fixturesError && !fixtureResult ? fixturesError : null
      : live.error && !live.result && fixturesError && !fixtureResult
        ? `${live.error} ${fixturesError}` : null;
  const retry = () => {
    if (category === "live" || category === "interrupted" || category === "stumps" || category === "other") live.retry();
    if (category !== "live") setFixtureRetry(version => version + 1);
  };
  const liveTimestamp = live.result?.fetchedAt;
  const fixtureTimestamp = fixtureResult?.fetchedAt;
  const tabLabel = matchTabs.find(tab => tab.category === category)?.label ?? "matches";
  const emptyTitle: Record<SportScoreCategory, string> = {
    live: "No live matches", upcoming: "No upcoming matches", results: "No completed matches",
    interrupted: "No interrupted or delayed matches", stumps: "No matches at stumps / end of day",
    other: "No matches with another provider status",
  };
  return <section className={`shell sportscore-section${compact ? " sportscore-section-compact" : ""}`} aria-labelledby={compact ? "sportscore-home-title" : "sportscore-live-title"}>
    <div className="section-heading">
      <div><span className="eyebrow">REAL MATCH CENTRE</span>
        <h2 id={compact ? "sportscore-home-title" : "sportscore-live-title"}>Live cricket</h2>
        <p className="muted">SportScore matches are kept separate from the simulated Krikbuzz demo.</p>
      </div>
      <label className="sportscore-date">Fixture date <input type="date" value={date} onChange={event => setDate(event.target.value)} /></label>
    </div>
    <div className="category-tabs sportscore-category-tabs" aria-label="Match categories">
      {matchTabs.map(tab => <button key={tab.category} aria-pressed={category === tab.category} onClick={() => setCategory(tab.category)}>{tab.label}</button>)}
    </div>
    <div className="sportscore-heading-actions">
      {liveTimestamp !== undefined && <span className="freshness-label" role="status">Live feed {live.result?.stale ? "stale · last success " : "updated "}{new Date(liveTimestamp).toLocaleTimeString()}</span>}
      {fixtureTimestamp !== undefined && <span className="freshness-label">Fixtures {fixtureResult?.stale ? "stale · last success " : "updated "}{new Date(fixtureTimestamp).toLocaleTimeString()}</span>}
      <button type="button" className="text-button sportscore-refresh" onClick={retry} aria-label={`Refresh ${tabLabel.toLowerCase()} matches`}>
        <RefreshCw size={15} /> Refresh
      </button>
    </div>
    {waiting && !visible.length ? <LoadingState label={`Loading ${tabLabel.toLowerCase()} matches`} />
      : error && !visible.length ? <ErrorState message={error} retry={retry} />
      : !visible.length ? <EmptyState title={emptyTitle[category]}>
        {category === "upcoming" || category === "results"
          ? `SportScore returned no ${category} matches for ${date}.`
          : "No matches with this provider status were returned."}
      </EmptyState>
      : <div className="match-grid grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
        {visible.map((item, index) => <ProviderMatchCard key={identity(item.match)} match={item.match}
          featured={category === "live" && index === 0} />)}
      </div>}
    {error && visible.length > 0 && <p className="sportscore-inline-error" role="status">Refresh failed; showing last successful data. {error}</p>}
    {live.result?.stale && <p className="sportscore-inline-error" role="status">Live feed is stale; provider refresh failed.</p>}
    {fixtureResult?.stale && <p className="sportscore-inline-error" role="status">Fixture data is stale; provider refresh failed.</p>}
    {attribution}
  </section>;
}




import { useEffect, useRef, useState } from "react";
import { Link, Route, Routes, useParams } from "react-router-dom";
import { api } from "./api";
import {
  BallByBallFeed, EmptyState, ErrorState, LiveScoreboard, LoadingState,
  RecentOvers,
} from "./components";
import { useLiveFeed } from "./useLiveFeed";
import { HomePage, MatchCentre } from "./home";
import { Footer, InformationPage, Navbar } from "./layout";
import { LoginPage, SignupPage } from "./auth";
import { PredictionPage, PredictionPanel } from "./predictions";
import { CommunityPanel } from "./community";
import { InningsSummaryPanel } from "./inningsSummary";
import { SportScoreMatchHub, SportScoreMatchPage } from "./sportScoreViews";
import type { Match } from "./types";

function useMatches() {
  const [matches, setMatches] = useState<Match[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const matchesLoaded = useRef(false);
  useEffect(() => {
    const controller = new AbortController();
    let pending = false;
    setLoading(true);
    setError(null);
    async function refresh() {
      if (pending || controller.signal.aborted) return;
      pending = true;
      try {
        const data = await api.matches(controller.signal);
        if (!controller.signal.aborted) {
          matchesLoaded.current = true;
          setMatches(previous => JSON.stringify(previous) === JSON.stringify(data) ? previous : data);
          setError(null);
          setLoading(false);
        }
      } catch (err) {
        if (!controller.signal.aborted) {
          setLoading(false);
          setError(previous => previous || (matchesLoaded.current ? null :
            err instanceof Error ? err.message : "Unable to load matches."));
        }
      } finally {
        pending = false;
      }
    }
    void refresh();
    const interval = setInterval(() => { if (!document.hidden) void refresh(); }, 15000);
    const online = () => { void refresh(); };
    window.addEventListener("online", online);
    return () => {
      controller.abort();
      clearInterval(interval);
      window.removeEventListener("online", online);
    };
  }, [attempt]);
  return { matches, loading, error, retry: () => setAttempt(n => n + 1) };
}

type MatchData = ReturnType<typeof useMatches>;

function MatchDetail({ match }: { match: Match }) {
  const feed = useLiveFeed(match.id, "history", true);
  const ball = feed.balls.at(-1);
  return <>
    <Link className="back-link" to="/live">← Back to live scores</Link>
    {feed.loading ? <LoadingState label="Loading match feed" /> : feed.error
      ? <ErrorState message={feed.error} retry={feed.retry} />
      : <>
        <LiveScoreboard match={match} ball={ball} connection={feed.connection} />
        <InningsSummaryPanel key={match.id} matchId={match.id} />
        <div className="detail-grid">
          <BallByBallFeed key={match.id} balls={feed.balls} hasOlder={feed.hasOlder}
            olderLoading={feed.olderLoading} olderError={feed.olderError} loadOlder={feed.loadOlder} />
          <aside className="side-panel">
            <PredictionPanel matchId={match.id} latestSeq={ball?.seq} />
            <CommunityPanel key={match.id} matchId={match.id} chatRevision={feed.chatRevision} />
            <RecentOvers balls={feed.balls} />
            <section className="panel match-info">
              <span className="eyebrow">MATCH DETAILS</span><h2>Match info</h2>
              <dl><div><dt>Match</dt><dd>{match.team_a} vs {match.team_b}</dd></div>
                <div><dt>Coverage</dt><dd>{match.is_demo ? "Simulated match" : "Match feed"}</dd></div>
                <div><dt>Status</dt><dd className="capitalize">{match.status}</dd></div></dl>
            </section>
          </aside>
        </div>
      </>}
  </>;
}

function MatchPage({ data }: { data: MatchData }) {
  const { id } = useParams();
  if (data.loading) return <LoadingState />;
  if (data.error) return <ErrorState message={data.error} retry={data.retry} />;
  const match = data.matches.find(m => m.id === id);
  if (!match) return <EmptyState title="Match not found">This match is not available.</EmptyState>;
  return <MatchDetail key={match.id} match={match} />;
}

function ProviderMatchRoute() {
  const { slug } = useParams();
  return slug ? <SportScoreMatchPage slug={slug} />
    : <div className="shell detail-page"><EmptyState title="Match unavailable">A provider match slug is required.</EmptyState></div>;
}

export function App() {
  const data = useMatches();
  return <>
    <a className="skip-link" href="#main">Skip to content</a>
    <Navbar />
    <main id="main" className="main-content">
      <Routes>
        <Route path="/" element={<HomePage data={data} />} />
        <Route path="/login" element={<LoginPage />} />
        <Route path="/signup" element={<SignupPage />} />
        <Route path="/live" element={<><div className="shell page-intro"><span className="eyebrow">CRICKET CENTRE</span><h1>Live Matches</h1><p>Follow provider live scores and the separate Krikbuzz demo feed.</p></div><SportScoreMatchHub /><MatchCentre data={data} mode="demo" /></>} />
        <Route path="/matches" element={<><div className="shell page-intro"><span className="eyebrow">CRICKET CENTRE</span><h1>All Matches</h1></div><MatchCentre data={data} mode="all" /></>} />
        <Route path="/matches/:id" element={<div className="shell detail-page"><MatchPage data={data} /></div>} />
        <Route path="/cricket/:slug" element={<ProviderMatchRoute />} />
        <Route path="/predictions" element={<PredictionPage matches={data.matches} />} />
        <Route path="/leaderboard" element={<PredictionPage matches={data.matches} leaderboardOnly />} />
        {["about", "contact", "privacy", "terms"].map(page =>
          <Route key={page} path={`/${page}`} element={<InformationPage page={page} />} />)}
        <Route path="*" element={<div className="shell detail-page"><EmptyState title="Page not found">Use the navigation to return to the cricket centre.</EmptyState></div>} />
      </Routes>
    </main>
    <Footer />
  </>;
}

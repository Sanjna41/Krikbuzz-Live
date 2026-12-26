import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "./AuthContext";
import { PredictionApiError, predictionApi, type Bucket, type Leader, type Prediction, type Target } from "./predictionApi";
import type { Match } from "./types";

type Options = { buckets: Bucket[]; target: Target | null };
const sameTarget = (a: Target | null | undefined, b: Target | null | undefined) =>
  !!a && !!b && a.innings === b.innings && a.over === b.over;
const earlierTarget = (a: Target, b: Target) =>
  a.innings < b.innings || (a.innings === b.innings && a.over < b.over);

export function PredictionPanel({ matchId, latestSeq, leaderboardOnly = false }: {
  matchId: string; latestSeq?: number; leaderboardOnly?: boolean;
}) {
  const { user, token } = useAuth();
  const [options, setOptions] = useState<Options | null>(null);
  const [mine, setMine] = useState<Prediction[]>([]);
  const [leaders, setLeaders] = useState<Leader[]>([]);
  const [selected, setSelected] = useState<Bucket | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [optionsError, setOptionsError] = useState<string | null>(null);
  const [statsError, setStatsError] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [closedTarget, setClosedTarget] = useState<Target | null>(null);
  const conflictTarget = useRef<Target | null>(null);
  const refreshOptionsRef = useRef<(force?: boolean) => Promise<Target | null | undefined>>(async () => undefined);
  const refreshStatsRef = useRef<(force?: boolean) => Promise<void>>(async () => {});
  const scope = useRef(0);
  const previousSeq = useRef(latestSeq);

  useEffect(() => {
    const controller = new AbortController();
    scope.current++;
    setOptions(null); setMine([]); setLeaders([]); setSelected(null);
    setError(null); setOptionsError(null); setStatsError(null);
    setNotice(""); setClosedTarget(null); setBusy(false);
    conflictTarget.current = null;
    let optionsController: AbortController | null = null;
    let statsController: AbortController | null = null;
    let optionVersion = 0;
    let statsVersion = 0;
    let optionsPending = false;
    let statsPending = false;
    let optionsQueued = false;
    let statsQueued = false;
    let watermark: Target | null = null;
    let noTargetConfirmed = false;

    async function refreshOptions(force = false): Promise<Target | null | undefined> {
      if (controller.signal.aborted) return;
      if (optionsPending && !force) { optionsQueued = true; return; }
      const version = ++optionVersion;
      optionsController?.abort();
      const requestController = new AbortController();
      optionsController = requestController;
      optionsPending = true;
      try {
        let next = await predictionApi.options(matchId, requestController.signal);
        if (controller.signal.aborted || version !== optionVersion) return;
        // A null target has no sequence to compare with the watermark. Confirm
        // it with a fresh read before clearing a previously displayed target.
        if (!next.target && watermark && !noTargetConfirmed) {
          next = await predictionApi.options(matchId, requestController.signal);
          if (controller.signal.aborted || version !== optionVersion) return;
        }
        // A delayed response must not move the target back to an earlier over.
        if (next.target && watermark && earlierTarget(next.target, watermark)) return;
        if (next.target) watermark = next.target;
        noTargetConfirmed = next.target === null;
        setOptions(next);
        setOptionsError(null);
        const conflict = conflictTarget.current;
        if (conflict) {
          if (!next.target) {
            setNotice("The previous over has closed. No upcoming prediction target is available yet.");
          } else if (earlierTarget(conflict, next.target)) {
            setNotice("The previous over has started. The prediction target has moved forward.");
            conflictTarget.current = null;
          } else {
            setNotice("The previous over is no longer open. Waiting for the next prediction target.");
          }
        }
        return next.target;
      } catch (err) {
        if (!controller.signal.aborted && version === optionVersion)
          setOptionsError(err instanceof Error ? err.message : "Unable to load prediction options.");
      } finally {
        requestController.abort();
        if (version === optionVersion) {
          optionsController = null;
          optionsPending = false;
          if (optionsQueued && !controller.signal.aborted) {
            optionsQueued = false;
            void refreshOptions();
          }
        }
      }
    }

    async function refreshStats(force = false): Promise<void> {
      if (controller.signal.aborted) return;
      if (statsPending && !force) { statsQueued = true; return; }
      const version = ++statsVersion;
      statsController?.abort();
      const requestController = new AbortController();
      statsController = requestController;
      statsPending = true;
      try {
        const [board, own] = await Promise.all([
          predictionApi.leaderboard(matchId, requestController.signal),
          token ? predictionApi.mine(matchId, token, requestController.signal) : Promise.resolve([]),
        ]);
        if (controller.signal.aborted || version !== statsVersion) return;
        setLeaders(board); setMine(own); setStatsError(null);
      } catch (err) {
        if (!controller.signal.aborted && version === statsVersion)
          setStatsError(err instanceof Error ? err.message : "Unable to load predictions.");
      } finally {
        requestController.abort();
        if (version === statsVersion) {
          statsController = null;
          statsPending = false;
          if (statsQueued && !controller.signal.aborted) {
            statsQueued = false;
            void refreshStats();
          }
        }
      }
    }

    refreshOptionsRef.current = refreshOptions;
    refreshStatsRef.current = refreshStats;
    void refreshOptions(); void refreshStats();
    const timer = window.setInterval(() => { void refreshOptions(); void refreshStats(); }, 4000);
    return () => {
      controller.abort();
      optionsController?.abort();
      statsController?.abort();
      scope.current++;
      window.clearInterval(timer);
      refreshOptionsRef.current = async () => undefined;
      refreshStatsRef.current = async () => {};
    };
  }, [matchId, token]);

  useEffect(() => {
    if (previousSeq.current !== latestSeq) {
      previousSeq.current = latestSeq;
      void refreshOptionsRef.current();
      void refreshStatsRef.current();
    }
  }, [latestSeq]);

  const target = options?.target;
  const submitted = target && mine.find(p => p.innings === target.innings && p.over_number === target.over);
  const targetClosed = sameTarget(target, closedTarget);
  useEffect(() => { setSelected(null); }, [matchId, target?.innings, target?.over]);

  async function submit() {
    if (!target || !selected || !token || busy || targetClosed) return;
    const currentScope = scope.current;
    setBusy(true); setNotice(""); setError(null);
    try {
      const prediction = await predictionApi.submit(matchId, target, selected, token);
      if (scope.current !== currentScope) return;
      setMine(previous => [...previous.filter(p => p.id !== prediction.id), prediction]);
      setNotice("Prediction submitted."); setSelected(null);
      void refreshStatsRef.current(true);
    } catch (err) {
      if (scope.current !== currentScope) return;
      if (err instanceof PredictionApiError && err.status === 409) {
        setSelected(null);
        const closed = err.message === "This over is not open for predictions";
        if (closed) {
          setClosedTarget(target);
          conflictTarget.current = target;
          setNotice("The previous over has started or closed. Refreshing the prediction target.");
        } else {
          setError(err.message);
        }
        void refreshStatsRef.current(true);
        await refreshOptionsRef.current(true);
      } else {
        setError(err instanceof Error ? err.message : "Prediction could not be submitted.");
      }
    } finally { if (scope.current === currentScope) setBusy(false); }
  }

  const retry = () => {
    setError(null);
    void refreshOptionsRef.current(true);
    void refreshStatsRef.current(true);
  };

  return <div className="prediction-stack">
    {!leaderboardOnly && <section className="panel prediction-panel" aria-labelledby="prediction-title">
      <span className="eyebrow">FAN PREDICTIONS</span><h2 id="prediction-title">Predict the next over</h2>
      {(error || optionsError || statsError) && <p role="alert" className="prediction-error">{error || optionsError || statsError} <button className="text-button" onClick={retry}>Retry</button></p>}
      {notice && <p role="status" className="prediction-notice">{notice}</p>}
      {!options ? <p className="muted">Loading prediction options…</p>
        : !target ? <p className="muted">No upcoming over is open for predictions.</p>
        : <>
          <p className="muted">Innings {target.innings} · Over {target.over + 1}</p>
          {submitted ? <p className="prediction-notice">Your prediction · {submitted.bucket} runs · {submitted.status}</p>
            : !user || !token ? <p><Link className="button button-secondary" to="/login">Sign in to predict</Link></p>
            : user.role !== "fan" ? <p className="muted">Fan accounts can submit predictions.</p>
            : <>
              <fieldset className="bucket-picker" disabled={targetClosed || busy}><legend>Choose total runs</legend>
                {options.buckets.map(bucket => <label key={bucket}>
                  <input type="radio" name={`bucket-${matchId}`} checked={selected === bucket}
                    onChange={() => { setSelected(bucket); setNotice(""); setError(null); }} />{bucket}
                </label>)}
              </fieldset>
              <button className="button button-primary" disabled={!selected || busy || targetClosed} onClick={() => void submit()}>
                {busy ? "Submitting…" : "Submit prediction"}
              </button>
            </>}
        </>}
      {mine.length > 0 && <details className="prediction-history"><summary>Your predictions</summary>
        <ul>{[...mine].reverse().map(p => <li key={p.id}>Innings {p.innings}, over {p.over_number + 1} · {p.bucket} · {
          p.status === "pending"
            ? target?.innings === p.innings && target.over === p.over_number ? "Submitted" : "Locked · awaiting result"
            : p.status === "void" ? "Over not played" : `${p.points} points`
        }</li>)}</ul>
      </details>}
    </section>}
    <section className="panel prediction-panel" aria-labelledby="leaderboard-title">
      <span className="eyebrow">MATCH RANKINGS</span><h2 id="leaderboard-title">Leaderboard</h2>
      {leaderboardOnly && (error || optionsError || statsError) && <p role="alert" className="prediction-error">{error || optionsError || statsError} <button className="text-button" onClick={retry}>Retry</button></p>}
      {!leaders.length ? <p className="muted">No predictions submitted yet.</p>
        : <div className="leader-table-wrap"><table className="leader-table">
          <thead><tr><th>Rank</th><th>Fan</th><th>Points</th><th>Correct</th></tr></thead>
          <tbody>{leaders.map(leader => <tr key={leader.user_id}><td>{leader.rank}</td>
            <td>{leader.username}</td><td>{leader.total_points}</td><td>{leader.correct_predictions}</td></tr>)}</tbody>
        </table></div>}
    </section>
  </div>;
}

export function PredictionPage({ matches, leaderboardOnly = false }: { matches: Match[]; leaderboardOnly?: boolean }) {
  const [chosen, setChosen] = useState("");
  const id = matches.some(m => m.id === chosen) ? chosen : matches[0]?.id;
  return <div className="shell detail-page prediction-page">
    <span className="eyebrow">FAN ZONE</span><h1>{leaderboardOnly ? "Match leaderboard" : "Predictions"}</h1>
    {id ? <>
      <label className="match-selector">Match <select value={id} onChange={e => setChosen(e.target.value)}>
        {matches.map(m => <option key={m.id} value={m.id}>{m.team_a} vs {m.team_b}</option>)}
      </select></label>
      <PredictionPanel key={id} matchId={id} leaderboardOnly={leaderboardOnly} />
    </> : <p className="muted">No matches available.</p>}
  </div>;
}

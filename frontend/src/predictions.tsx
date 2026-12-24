import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "./AuthContext";
import { predictionApi, type Bucket, type Leader, type Prediction, type Target } from "./predictionApi";
import type { Match } from "./types";

export function PredictionPanel({ matchId, latestSeq, leaderboardOnly = false }: {
  matchId: string; latestSeq?: number; leaderboardOnly?: boolean;
}) {
  const { user, token } = useAuth();
  const [options, setOptions] = useState<{ buckets: Bucket[]; target: Target | null } | null>(null);
  const [mine, setMine] = useState<Prediction[]>([]);
  const [leaders, setLeaders] = useState<Leader[]>([]);
  const [selected, setSelected] = useState<Bucket | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    let pending = false;
    async function refresh() {
      if (pending) return;
      pending = true;
      try {
        const [next, board, own] = await Promise.all([
          predictionApi.options(matchId, controller.signal),
          predictionApi.leaderboard(matchId, controller.signal),
          token ? predictionApi.mine(matchId, token, controller.signal) : Promise.resolve([]),
        ]);
        if (!controller.signal.aborted) {
          setOptions(next); setLeaders(board); setMine(own); setError(null);
        }
      } catch (err) {
        if (!controller.signal.aborted) setError(err instanceof Error ? err.message : "Unable to load predictions.");
      } finally { pending = false; }
    }
    void refresh();
    const timer = window.setInterval(() => { void refresh(); }, 4000);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [matchId, token, latestSeq, revision]);

  const target = options?.target;
  const submitted = target && mine.find(p => p.innings === target.innings && p.over_number === target.over);
  useEffect(() => {
    setSelected(null);
    setNotice("");
  }, [matchId, target?.innings, target?.over]);
  async function submit() {
    if (!target || !selected || !token || busy) return;
    setBusy(true); setNotice(""); setError(null);
    try {
      const prediction = await predictionApi.submit(matchId, target, selected, token);
      setMine(previous => [...previous, prediction]);
      setNotice("Prediction submitted."); setSelected(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Prediction could not be submitted.");
    } finally { setBusy(false); setRevision(n => n + 1); }
  }

  return <div className="prediction-stack">
    {!leaderboardOnly && <section className="panel prediction-panel" aria-labelledby="prediction-title">
      <span className="eyebrow">FAN PREDICTIONS</span><h2 id="prediction-title">Predict the next over</h2>
      {error && <p role="alert" className="prediction-error">{error} <button className="text-button" onClick={() => setRevision(n => n + 1)}>Retry</button></p>}
      {notice && <p role="status" className="prediction-notice">{notice}</p>}
      {!options ? <p className="muted">Loading prediction options…</p>
        : !target ? <p className="muted">No upcoming over is open for predictions.</p>
        : <>
          <p className="muted">Innings {target.innings} · Over {target.over + 1}</p>
          {submitted ? <p className="prediction-notice">Your prediction · {submitted.bucket} runs · {submitted.status}</p>
            : !user || !token ? <p><Link className="button button-secondary" to="/login">Sign in to predict</Link></p>
            : user.role !== "fan" ? <p className="muted">Fan accounts can submit predictions.</p>
            : <>
              <fieldset className="bucket-picker"><legend>Choose total runs</legend>
                {options.buckets.map(bucket => <label key={bucket}>
                  <input type="radio" name={`bucket-${matchId}`} checked={selected === bucket}
                    onChange={() => setSelected(bucket)} />{bucket}
                </label>)}
              </fieldset>
              <button className="button button-primary" disabled={!selected || busy} onClick={() => void submit()}>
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
      {leaderboardOnly && error && <p role="alert" className="prediction-error">{error}</p>}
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

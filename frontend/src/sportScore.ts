const apiBase = (import.meta.env.VITE_API_BASE_URL || "").replace(/\/$/, "");
const LIVE_URL = `${apiBase}/api/cricket/live`;
const FIXTURES_URL = `${apiBase}/api/cricket/fixtures`;
const MATCH_URL = `${apiBase}/api/cricket/match`;
const LIVE_TTL_MS = 60_000;
const DETAIL_TTL_MS = 30_000;

export interface SportScoreInnings {
  runs: number | null;
  wickets: number | null;
  overs: string | null;
  super_over?: boolean;
}

export interface SportScoreMatch {
  slug: string | null;
  home: string;
  away: string;
  homeLogo: string | null;
  awayLogo: string | null;
  competitionLogo: string | null;
  homeScore: string | null;
  awayScore: string | null;
  status: string | null;
  statusText: string | null;
  time: string | null;
  competition: string | null;
  venue: string | null;
  coverageMlive: boolean | null;
  homeInnings: SportScoreInnings[];
  awayInnings: SportScoreInnings[];
  resultText: string | null;
  providerUpdatedAt: string | null;
}

export type SportScoreCategory = "live" | "upcoming" | "results" | "interrupted" | "stumps" | "other";

export interface SportScoreResult<T> {
  data: T;
  fetchedAt: number;
  stale: boolean;
}

type CacheEntry<T> = { data?: T; fetchedAt?: number; promise?: Promise<SportScoreResult<T>> };
const cache = new Map<string, CacheEntry<unknown>>();

function record(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown> : null;
}

function text(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function imageUrl(value: unknown): string | null {
  const candidate = text(value);
  if (!candidate) return null;
  try {
    const url = new URL(candidate);
    return url.protocol === "https:" ? url.toString() : null;
  } catch { return null; }
}

function slugFromProviderUrl(value: unknown): string | null {
  const candidate = text(value);
  if (!candidate) return null;
  try {
    const url = new URL(candidate, "https://sportscore.com");
    if (url.origin !== "https://sportscore.com") return null;
    const match = url.pathname.match(/^\/cricket\/match\/([^/]+)\/?$/);
    return match?.[1] ?? null;
  } catch { return null; }
}

function innings(value: unknown): SportScoreInnings[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap(item => {
    const row = record(item);
    if (!row) return [];
    const integer = (field: unknown) => typeof field === "number" && Number.isFinite(field) ? field : null;
    return [{
      runs: integer(row.runs), wickets: integer(row.wickets),
      overs: text(row.overs), super_over: row.super_over === true ? true : undefined,
    }];
  });
}

function unwrapMatch(value: unknown): Record<string, unknown> | null {
  const outer = record(value);
  if (!outer) return null;
  return record(outer.match) ?? outer;
}

function normalize(value: unknown): SportScoreMatch | null {
  const outer = record(value);
  const source = unwrapMatch(value);
  if (!source) return null;
  const teams = record(source.teams);
  const homeTeam = record(source.home_team) ?? record(teams?.home);
  const awayTeam = record(source.away_team) ?? record(teams?.away);
  const home = text(source.home) ?? text(homeTeam?.name);
  const away = text(source.away) ?? text(awayTeam?.name);
  if (!home || !away) return null;
  const cricket = record(source.cricket);
  const homeCricket = record(cricket?.home);
  const awayCricket = record(cricket?.away);
  const homeLogo = source.home_logo ?? source.home_image ?? source.home_badge ?? homeTeam?.logo;
  const awayLogo = source.away_logo ?? source.away_image ?? source.away_badge ?? awayTeam?.logo;
  const scoreText = (direct: unknown, nested: Record<string, unknown> | null) => {
    const directText = text(direct);
    if (directText && !/^[-–—]+$/.test(directText)) return directText;
    const nestedText = text(nested?.score_text);
    if (nestedText && !/^[-–—]+$/.test(nestedText)) return nestedText;
    const runs = typeof nested?.runs === "number" && Number.isFinite(nested.runs) ? nested.runs : null;
    const wickets = typeof nested?.wickets === "number" && Number.isFinite(nested.wickets) ? nested.wickets : null;
    if (runs === null) return null;
    const overs = text(nested?.overs);
    return `${runs}${wickets === null ? "" : `/${wickets}`}${overs ? ` (${overs})` : ""}`;
  };
  return {
    slug: text(outer?.slug) ?? text(source.slug) ?? text(outer?.match_slug) ?? slugFromProviderUrl(source.url),
    home, away,
    homeLogo: imageUrl(homeLogo), awayLogo: imageUrl(awayLogo),
    competitionLogo: imageUrl(source.competition_logo),
    homeScore: scoreText(source.home_score_text ?? source.home_score, homeCricket),
    awayScore: scoreText(source.away_score_text ?? source.away_score, awayCricket),
    status: text(source.status), statusText: text(source.status_text) ?? text(source.statusText),
    time: text(source.time) ?? text(source.start_time) ?? text(source.date),
    competition: text(source.competition), venue: text(source.venue),
    coverageMlive: typeof source.coverage_mlive === "boolean" ? source.coverage_mlive : null,
    homeInnings: innings(source.home_innings), awayInnings: innings(source.away_innings),
    resultText: text(source.result_text),
    providerUpdatedAt: text(source.updated_at) ?? text(outer?.updated_at),
  };
}

export function classifySportScoreMatch(match: SportScoreMatch): SportScoreCategory {
  const raw = `${match.status ?? ""} ${match.statusText ?? ""}`.trim().toLowerCase();
  const status = raw.replace(/[._-]+/g, " ").replace(/\s+/g, " ");
  if (/\bstumps\b|end of day|close of play|play has ended for the day/.test(status)) return "stumps";
  if (/delay|delayed|rain|weather|interrupted|postponed|abandoned|cancelled|canceled|suspended/.test(status)) return "interrupted";
  if (/scheduled|upcoming|not started|yet to start|fixture|starts at|will start/.test(status)) return "upcoming";
  if (/\blive\b|in progress|in play|ongoing|innings break|lunch|tea break|drinks break/.test(status)) return "live";
  if (/finished|completed|complete|full time|final|no result|won by|match drawn|drawn|tied/.test(status) || match.resultText) return "results";
  return "other";
}

function unwrapList(value: unknown): unknown[] | null {
  if (Array.isArray(value)) return value;
  const root = record(value);
  for (const key of ["matches", "fixtures", "data", "results"]) {
    if (Array.isArray(root?.[key])) return root[key] as unknown[];
  }
  const single = unwrapMatch(value);
  return single ? [value] : null;
}

function normalizeList(value: unknown): SportScoreMatch[] {
  const rows = unwrapList(value);
  if (!rows) throw new Error("SportScore returned an unsupported response shape.");
  return rows.map(normalize).filter((match): match is SportScoreMatch => match !== null);
}

async function request<T>(key: string, url: string, ttl: number, parse: (value: unknown) => T, force = false): Promise<SportScoreResult<T>> {
  const now = Date.now();
  let entry = cache.get(key) as CacheEntry<T> | undefined;
  if (!force && entry?.data !== undefined && entry.fetchedAt !== undefined && now - entry.fetchedAt < ttl) {
    return { data: entry.data, fetchedAt: entry.fetchedAt, stale: false };
  }
  if (!entry) { entry = {}; cache.set(key, entry as CacheEntry<unknown>); }
  const activeEntry = entry;
  if (!activeEntry.promise) {
    activeEntry.promise = fetch(url, { headers: { Accept: "application/json" }, signal: AbortSignal.timeout(14_000) })
      .then(async response => {
        if (!response.ok) throw new Error(`SportScore returned HTTP ${response.status}.`);
        const parsed = parse(await response.json());
        const providerFetchTime = Date.parse(response.headers.get("X-SportScore-Fetched-At") ?? "");
        activeEntry.data = parsed;
        activeEntry.fetchedAt = Number.isFinite(providerFetchTime) ? providerFetchTime : Date.now();
        return { data: parsed, fetchedAt: activeEntry.fetchedAt, stale: response.headers.get("X-SportScore-Stale") === "true" };
      })
      .finally(() => { activeEntry.promise = undefined; });
  }
  try {
    return await activeEntry.promise;
  } catch {
    if (activeEntry.data !== undefined && activeEntry.fetchedAt !== undefined) {
      return { data: activeEntry.data, fetchedAt: activeEntry.fetchedAt, stale: true };
    }
    cache.delete(key);
    throw new Error("SportScore data is temporarily unavailable. Please try again.");
  }
}

export function getSportScoreLive(force = false): Promise<SportScoreResult<SportScoreMatch[]>> {
  return request("live", LIVE_URL, LIVE_TTL_MS, normalizeList, force);
}

export function getSportScoreFixtures(date: string, force = false): Promise<SportScoreResult<SportScoreMatch[]>> {
  const params = new URLSearchParams({ date });
  return request(`fixtures:${date}`, `${FIXTURES_URL}?${params}`, 5 * 60_000, normalizeList, force);
}

export function getSportScoreMatch(slug: string, force = false): Promise<SportScoreResult<SportScoreMatch | null>> {
  const params = new URLSearchParams({ slug });
  return request(`match:${slug}`, `${MATCH_URL}?${params}`, DETAIL_TTL_MS, value => normalize(value), force);
}

export function clearSportScoreCacheForTests(): void { cache.clear(); }

export interface Match {
  id: string;
  team_a: string;
  team_b: string;
  status: string;
  is_demo: boolean;
}

export interface Ball {
  seq: number;
  match_id: string;
  innings: number;
  over_number: number;
  ball_number: number;
  runs_off_bat: number;
  extras: number;
  extra_type: string | null;
  total_runs: number;
  is_legal: boolean;
  is_wicket: boolean;
  wicket_type: string | null;
  timestamp: string;
  innings_runs: number;
  innings_wickets: number;
  legal_balls: number;
  overs: string;
  run_rate: number | null;
}

export type Connection = "LIVE" | "RECONNECTING" | "DISCONNECTED";

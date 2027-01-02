export interface HealthPayload {
  status: string;
  service: string;
  version: string;
  pid: number;
  games: number;
}

export interface CatalogGame {
  id: string;
  title: string;
  available: boolean;
  note?: string;
}

export interface EngineStrength {
  skill_level: number;
  target_elo: number | null;
  depth: number;
  time_limit: number;
  threads: number;
  hash_mb: number;
  auto_resign_cp: number;
}

export interface EngineRecord {
  id: string;
  name: string;
  kind: "uci" | "builtin";
  path: string;
  builtin: string;
  rating: number;
  strength: EngineStrength;
  available: boolean;
  builtin_default: boolean;
}

export interface CareerStats {
  moves: number;
  moves_by_piece: Record<string, number>;
  captures: number;
  captures_by_piece: Record<string, number>;
  lost_pieces: number;
  lost_by_piece: Record<string, number>;
  en_passant: number;
  castle_kingside: number;
  castle_queenside: number;
  promotions: number;
  promotions_by_piece: Record<string, number>;
  checks_given: number;
  times_checked: number;
  undos: number;
  wins_white: number;
  wins_black: number;
  wins_by_reason: Record<string, number>;
  losses_by_reason: Record<string, number>;
  draws_by_reason: Record<string, number>;
  annotations: Record<string, number>;
  cp_loss_total: number;
  cp_loss_samples: number;
  avg_cp_loss: number | null;
  player_think_ms: number;
  opponent_think_ms: number;
  opponent_moves: number;
  game_duration_ms: number;
  avg_move_time_ms: number | null;
  avg_game_duration_ms: number | null;
  longest_move_ms: number;
  shortest_move_ms: number | null;
  best_comeback_cp: number;
  worst_blown_lead_cp: number;
  max_move_gain_cp: number;
  max_move_loss_cp: number;
  longest_move?: { san?: string; color?: string; ms?: number } | null;
  shortest_move?: { san?: string; color?: string; ms?: number } | null;
}

export interface GameStats extends Partial<CareerStats> {
  comeback_cp?: number;
  blown_lead_cp?: number;
  min_eval_cp?: number;
  max_eval_cp?: number;
}

export interface CareerRecord {
  rating: number;
  peak_rating: number;
  wins: number;
  losses: number;
  draws: number;
  streak: number;
  best_streak: number;
  games: number;
  stats?: CareerStats;
}

export interface HistoryEntry {
  id: string;
  played_at: number;
  mode: string;
  variant: string;
  opponent_id: string;
  opponent_name: string;
  opponent_rating: number;
  player_color: string;
  result: string;
  reason: string;
  rating_before: number;
  rating_after: number;
  delta: number;
  moves: string[];
  starting_fen: string;
  time_mode: string;
  clock_minutes: number;
  clock_increment: number;
  player: string;
  stats?: GameStats;
}

export interface TimeControl {
  key: string;
  minutes: number;
  increment: number;
  category: string;
  reminder: number;
}

export interface ActiveCareer {
  session_id: string;
  career_mode: string;
  opponent_name: string;
  opponent_id: string;
  player_color: string;
  moves: number;
  turn: string;
  created_at: number;
  time_mode: string;
  clock?: ChessSnapshot["clock"];
}

export interface ChessOptions {
  engines: EngineRecord[];
  career: CareerRecord;
  history: HistoryEntry[];
  active_career?: ActiveCareer | null;
  time_controls: TimeControl[];
  defaults: {
    mode: string;
    career_mode: string;
    opponent_id: string;
    time_mode: string;
    clock_minutes: number;
    clock_increment: number;
    player_rating: number;
    recommended_elo: number;
    casual_rating: number;
  };
  stockfish: {
    available: boolean;
    bundled: boolean;
    version: string;
  };
  analysis: {
    enabled: boolean;
    depth: number;
    time_limit: number;
  };
  lichess?: {
    ai_level_estimates: Record<string, number>;
    ranked_ai_level: number;
    puzzle_stats?: PuzzleStats;
  };
}

export interface EngineMeasurementAnchor {
  rating: number;
  engine: string;
  games: number;
  wins: number;
  draws: number;
  losses: number;
}

export interface EngineMeasurement {
  engine_id: string;
  rating: number;
  method: string;
  stored: boolean;
  games?: number;
  wins?: number;
  draws?: number;
  losses?: number;
  score?: number;
  anchors?: EngineMeasurementAnchor[];
}

export type ProfileResponse = Partial<ChessOptions> & {
  ok: boolean;
  engine?: EngineRecord;
  removed?: boolean;
  measurement?: EngineMeasurement;
  message?: string;
};

export interface SnapshotPiece {
  square: string;
  color: "white" | "black";
  type: string;
  piece: string;
}

export interface LegalMove {
  uci: string;
  san: string;
  from: string;
  to: string;
  promotion: string | null;
  capture: boolean;
  check: boolean;
}

export interface MoveAnnotation {
  category: string;
  symbol: string;
  delta_cp: number | null;
  loss_cp: number | null;
}

export interface MoveRecord {
  uci: string;
  san: string;
  from: string;
  to: string;
  promotion: string | null;
  capture: string | null;
  capture_square: string | null;
  color: "white" | "black";
  piece?: string | null;
  fen: string;
  check?: boolean;
  en_passant?: boolean;
  castle?: string | null;
  annotation?: MoveAnnotation | null;
}

export interface AnalysisInfo {
  fen: string;
  depth: number | null;
  score: { type: "cp" | "mate"; value: number } | null;
  pv: string[];
  pv_san: string[];
  bestmove: string | null;
  nodes?: number | null;
  terminal?: boolean;
  error?: string;
}

export interface SideInfo {
  id: string;
  name: string;
  kind: string;
  rating: number;
  strength?: Partial<EngineStrength> | null;
}

export interface GameOutcome {
  winner: "white" | "black" | null;
  draw: boolean;
  reason: string;
  termination?: string;
  fen: string;
}

export interface LastResult {
  mode: string;
  result: "win" | "loss" | "draw";
  rating_delta: number;
  rating_before: number | null;
  rating_after: number | null;
  reason: string;
  stats?: GameStats;
}

export interface ClockState {
  enabled: boolean;
  minutes: number;
  increment: number;
  white_ms: number;
  black_ms: number;
  turn: "white" | "black";
  running: boolean;
}

export interface PendingMove {
  uci: string;
  san: string;
  from: string;
  to: string;
  promotion: string | null;
  color: "white" | "black";
  piece?: string | null;
  capture?: string | null;
  capture_square?: string | null;
  check?: boolean;
}

export interface ChessSnapshot {
  session_id: string;
  fen: string;
  start_fen: string;
  turn: "white" | "black";
  check: boolean;
  pieces: SnapshotPiece[];
  legal: LegalMove[];
  pending_move: PendingMove | null;
  status: string;
  in_check: boolean;
  moves: MoveRecord[];
  annotations: Array<MoveAnnotation | null>;
  last_move: MoveRecord | null;
  hint: { uci: string; san: string; from: string; to: string } | null;
  analysis: AnalysisInfo | null;
  flipped: boolean;
  captured: { white: string[]; black: string[] };
  kings: { white: string | null; black: string | null };
  mode: "career" | "sandbox";
  career_mode: "ranked" | "casual" | null;
  players: Record<"white" | "black", SideInfo>;
  player_color: "white" | "black";
  engine_color: "white" | "black" | null;
  engine_thinking: boolean;
  paused: boolean;
  game_over: boolean;
  outcome: GameOutcome | null;
  result_text: string;
  last_result: LastResult | null;
  history_entry: Record<string, unknown> | null;
  rating: number | null;
  career: CareerRecord;
  analysis_allowed: boolean;
  hint_allowed: boolean;
  opponent_rating: number | null;
  recommended_rating: number | null;
  engine_strength: EngineStrength | null;
  clock: ClockState;
  time_mode: "realtime" | "correspondence";
  move_reminder: number;
  reminder_at: number;
  pgn: string;
  error: string;
  external?: boolean;
  external_platform?: string | null;
  external_game_id?: string | null;
  external_url?: string | null;
}

export interface SessionView {
  session_id: string;
  game_id: string;
  state: ChessSnapshot;
}

export interface SseMessage {
  type: string;
  payload: unknown;
}

export interface LichessAccount {
  id: string | null;
  username: string;
  title?: string | null;
  online?: boolean | null;
  ratings?: Record<string, number>;
}

export interface LichessGame {
  id: string;
  color: "white" | "black";
  fen: string;
  turn: "white" | "black";
  is_my_turn: boolean;
  last_move: { from: string; to: string } | null;
  opponent: {
    id?: string | null;
    name: string;
    rating?: number | null;
    title?: string | null;
  };
  speed?: string | null;
  perf?: string | null;
  rated?: boolean;
  variant?: string | null;
  seconds_left?: number | null;
  has_moved?: boolean;
  pieces: SnapshotPiece[];
  legal: LegalMove[];
  status?: string | null;
}

export interface LichessPuzzle {
  id: string;
  fen: string;
  turn: "white" | "black";
  /** Fixed orientation colour: the side the solver moves first. */
  solver_color?: "white" | "black";
  pieces: SnapshotPiece[];
  legal: LegalMove[];
  rating: number | null;
  themes: string[];
  plays: number | null;
  game_id: string | null;
  solution_length: number;
  index: number;
  solved: boolean;
  wrong: boolean;
  message: string;
  last_move: { from: string; to: string } | null;
  last_san?: string | null;
  last_capture?: boolean;
  last_piece?: string | null;
  last_color?: "white" | "black" | null;
  last_check?: boolean;
  check?: boolean;
}

export interface PuzzleStats {
  successful_moves: number;
  failed_moves: number;
  completed_count: number;
  completed_avg_rating: number | null;
  solved_without_answer_count: number;
  solved_without_answer_avg_rating: number | null;
  no_hint_count: number;
  no_hint_avg_rating: number | null;
  no_wrong_count: number;
  no_wrong_avg_rating: number | null;
  perfect_count: number;
  perfect_avg_rating: number | null;
  hints_used: number;
  answers_viewed: number;
  skipped_count: number;
}

export interface LichessPuzzleHint {
  stage: "piece" | "solution";
  from?: string;
  to?: string;
  uci?: string;
  san?: string;
  line?: string[];
  piece?: string;
  color?: "white" | "black";
  index?: number;
  solved?: boolean;
}

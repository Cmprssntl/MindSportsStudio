import { sendAction } from "../api";
import { announceBoardMove, playBoardSound } from "../audio";
import {
  ANNOTATION_LABELS,
  escapeHtml,
  formatClock,
  formatCp,
  otherColor,
  PIECE_NAMES,
  reasonLabel,
  sideLabel,
  TIME_CATEGORY_LABELS,
  type SideColor,
} from "../format";
import type {
  ChessOptions,
  ChessSnapshot,
  EngineRecord,
  MoveRecord,
  SessionView,
  SseMessage,
} from "../types";
import {
  annotationColor,
  kingsFromPieces,
  pieceImageSrc,
  piecesFromFen,
  renderBoard,
  renderIdleBoard,
  renderPromotion,
  type BoardAnimation,
  type BoardAnimationCapture,
  type BoardAnimationMove,
  type BoardView,
} from "./board";

export interface GameViewCallbacks {
  onSwitchMode: () => void;
  onBackTitle: () => void;
  onReselectSandbox: () => void;
  onReselectSetup: () => void;
  onGameOver: () => void;
}

const FILES = ["a", "b", "c", "d", "e", "f", "g", "h"];

function moveAnnouncement(move: MoveRecord): string {
  const side = move.color === "white" ? "白方" : "黑方";
  const check = move.check ? "，将军" : "";
  if (move.castle === "kingside") return `${side}王翼易位${check}`;
  if (move.castle === "queenside") return `${side}后翼易位${check}`;
  const piece = PIECE_NAMES[(move.piece ?? "P").toUpperCase()] ?? "兵";
  if (move.promotion) {
    const promoted = PIECE_NAMES[move.promotion.toUpperCase()] ?? move.promotion;
    return `${side}兵升变为${promoted}，${move.san}${check}`;
  }
  const action = move.capture ? `吃 ${move.san}` : `走 ${move.san}`;
  return `${side}${piece}${action}${check}`;
}

function fileIndex(square: string): number {
  return FILES.indexOf(square[0] ?? "a");
}

export class ChessGameView {
  private readonly container: HTMLElement;
  private options: ChessOptions;
  private session: SessionView;
  private readonly callbacks: GameViewCallbacks;

  private selectedSquare: string | null = null;
  private pendingPromotion: { from: string; to: string; color: SideColor } | null = null;
  private mutationInFlight = false;
  private tickInFlight = false;
  private toastTimer: number | null = null;
  private pgnText = "";
  private showAnnotations = true;
  private replayPly: number | null = null;
  private pendingAnimation: BoardAnimation | null = null;
  private animationDurationMs = 400;
  private animationInProgress = false;
  private animationTimer: number | null = null;
  private deferredView: SessionView | null = null;
  private lastBoardSignature: string | null = null;
  private sidebarCollapsed = false;
  private clockTimer: number | null = null;
  private destroyed = false;
  private autoConfirmMove = false;
  private boardSoundEnabled = true;
  private moveAnnounceEnabled = true;

  private layoutEl!: HTMLElement;
  private boardEl!: HTMLElement;
  private promoEl!: HTMLElement;
  private playerTopEl!: HTMLElement;
  private playerBottomEl!: HTMLElement;
  private statusEl!: HTMLElement;
  private thinkingEl!: HTMLElement;
  private resultEl!: HTMLElement;
  private basicPanelEl!: HTMLElement;
  private actionsPanelEl!: HTMLElement;
  private movesPanelEl!: HTMLElement;
  private analysisPanelEl!: HTMLElement;
  private calibrationPanelEl!: HTMLElement;
  private evalBarEl!: HTMLElement;
  private evalWhiteEl!: HTMLElement;
  private toastEl!: HTMLElement;
  private pgnModalEl!: HTMLElement;
  private pgnTextEl!: HTMLTextAreaElement;
  private modeBadgeEl!: HTMLElement;
  private sidebarToggleEl!: HTMLButtonElement;

  private readonly keydownHandler = (event: KeyboardEvent): void => {
    if (!this.pendingPromotion) return;
    const key = event.key.toLowerCase();
    const map: Record<string, string> = { q: "q", r: "r", b: "b", n: "n" };
    if (map[key]) {
      event.preventDefault();
      this.commitPromotion(map[key]);
    }
  };

  constructor(
    container: HTMLElement,
    options: ChessOptions,
    initialView: SessionView,
    callbacks: GameViewCallbacks,
    animationDurationMs = 400,
    autoConfirmMove = false,
    boardSoundEnabled = true,
    moveAnnounceEnabled = true,
  ) {
    this.container = container;
    this.options = options;
    this.session = initialView;
    this.callbacks = callbacks;
    this.animationDurationMs = Math.max(0, Math.round(animationDurationMs));
    this.autoConfirmMove = autoConfirmMove;
    this.boardSoundEnabled = boardSoundEnabled;
    this.moveAnnounceEnabled = moveAnnounceEnabled;
  }

  setAnimationDuration(ms: number): void {
    this.animationDurationMs = Math.max(0, Math.round(ms));
  }

  setAutoConfirmMove(enabled: boolean): void {
    this.autoConfirmMove = enabled;
    if (!this.destroyed) this.renderState();
  }

  setAudioOptions(soundEnabled: boolean, announceEnabled: boolean): void {
    this.boardSoundEnabled = soundEnabled;
    this.moveAnnounceEnabled = announceEnabled;
  }

  get activeSessionId(): string {
    return this.session.session_id;
  }

  get isOver(): boolean {
    return this.session.state.game_over;
  }

  get state(): ChessSnapshot {
    return this.session.state;
  }

  mount(): void {
    try {
      const saved = window.localStorage.getItem("mss.showAnnotations");
      if (saved !== null) this.showAnnotations = saved !== "0";
      const collapsed = window.localStorage.getItem("mss.sidebarCollapsed");
      this.sidebarCollapsed = collapsed === "1";
    } catch {
      // localStorage can be unavailable in sandboxed contexts.
    }
    this.renderShell();
    this.queryElements();
    this.bindEvents();
    this.applySidebarState();
    this.renderState();
    this.clockTimer = window.setInterval(() => void this.tickClock(), 500);
  }

  destroy(): void {
    this.destroyed = true;
    if (this.clockTimer !== null) {
      window.clearInterval(this.clockTimer);
      this.clockTimer = null;
    }
    if (this.toastTimer !== null) {
      window.clearTimeout(this.toastTimer);
      this.toastTimer = null;
    }
    this.clearAnimationTimer();
    this.deferredView = null;
    window.removeEventListener("keydown", this.keydownHandler);
  }

  private clearAnimationTimer(): void {
    if (this.animationTimer !== null) {
      window.clearTimeout(this.animationTimer);
      this.animationTimer = null;
    }
    this.animationInProgress = false;
    this.pendingAnimation = null;
  }

  private scheduleAnimationEnd(duration: number): void {
    if (this.animationTimer !== null) {
      window.clearTimeout(this.animationTimer);
    }
    this.animationInProgress = true;
    this.animationTimer = window.setTimeout(
      () => this.finishAnimation(),
      Math.max(0, duration) + 40,
    );
  }

  private finishAnimation(): void {
    this.animationTimer = null;
    this.animationInProgress = false;
    const deferred = this.deferredView;
    this.deferredView = null;
    if (this.destroyed) return;
    if (deferred) {
      // Apply the newest snapshot now that the pieces have landed. It may
      // contain the opponent's reply, which gets its own move animation.
      this.updateSession(deferred);
    } else {
      // Re-render the settled position cleanly (and pick up any UI toggles
      // requested while the animation was running).
      this.lastBoardSignature = null;
      this.renderState();
    }
  }

  updateOptions(options: ChessOptions): void {
    this.options = options;
    if (this.destroyed) return;
    this.renderAnalysisPanel();
    this.renderCalibrationPanel();
  }

  handleSse(message: SseMessage): void {
    if (this.destroyed) return;
    if (message.type === "session_updated" || message.type === "session_created") {
      const view = message.payload as SessionView | null;
      if (
        view &&
        view.session_id === this.session.session_id &&
        view.state &&
        typeof view.state.fen === "string"
      ) {
        this.updateSession(view);
      }
    } else if (message.type === "reminder") {
      const payload = message.payload as {
        session_id?: string;
        seconds?: number;
        limit?: number;
      } | null;
      if (payload && payload.session_id === this.session.session_id) {
        this.toast(
          `思考时间提醒：本步已用 ${Math.floor(payload.seconds ?? 0)} 秒（阈值 ${payload.limit ?? 0} 秒）`,
          "warning",
        );
      }
    }
  }

  private engineById(id: string): EngineRecord | undefined {
    return this.options.engines.find((engine) => engine.id === id);
  }

  private renderShell(): void {
    this.container.innerHTML = `
      <div class="game-shell">
        <header class="game-topbar">
          <div class="game-topbar-left">
            <span class="game-title-mark">♞</span>
            <span class="game-title-text">国际象棋</span>
            <span id="game-mode-badge" class="badge accent"></span>
          </div>
          <div class="game-topbar-actions">
            <button type="button" class="secondary small" data-action="switch-mode">切换模式</button>
            <button type="button" class="secondary small" data-action="back-title">返回标题界面</button>
            <button type="button" class="secondary small" id="sidebar-toggle">折叠侧栏</button>
          </div>
        </header>
        <main class="game-layout" id="game-layout">
          <section class="board-area">
            <div id="player-top" class="player-strip hidden"></div>
            <div class="board-with-eval">
              <div id="eval-bar" class="eval-bar" title="局面评估（白方视角）">
                <div id="eval-white" class="eval-white"></div>
              </div>
              <div class="board-stage">
                <div id="board" class="board"></div>
                <div id="promotion" class="promotion hidden"></div>
              </div>
            </div>
            <div id="player-bottom" class="player-strip hidden"></div>
            <div class="status-row">
              <div id="game-status" class="game-status"></div>
              <span id="thinking-badge" class="thinking-badge hidden">引擎思考中…</span>
            </div>
            <div id="result-banner" class="result-banner hidden"></div>
          </section>
          <aside class="game-sidebar" id="game-sidebar">
            <section id="basic-panel" class="panel"></section>
            <section id="actions-panel" class="panel"></section>
            <section id="moves-panel" class="panel"></section>
            <section id="analysis-panel" class="panel"></section>
            <section id="calibration-panel" class="panel"></section>
          </aside>
        </main>
        <div id="toast" class="toast hidden" role="status"></div>
        <div id="pgn-modal" class="modal hidden">
          <div class="modal-card">
            <div class="modal-head">
              <h2>PGN 棋谱</h2>
              <button id="pgn-close" class="secondary small" type="button">关闭</button>
            </div>
            <textarea id="pgn-text" class="pgn-text" readonly rows="12"></textarea>
            <div class="button-row">
              <button id="pgn-copy" type="button">复制</button>
              <button id="pgn-download" class="secondary" type="button">下载 .pgn</button>
            </div>
          </div>
        </div>
      </div>
    `;
  }

  private queryElements(): void {
    const need = (selector: string): HTMLElement => {
      const el = this.container.querySelector<HTMLElement>(selector);
      if (!el) throw new Error(`missing UI element: ${selector}`);
      return el;
    };
    this.layoutEl = need("#game-layout");
    this.boardEl = need("#board");
    this.promoEl = need("#promotion");
    this.playerTopEl = need("#player-top");
    this.playerBottomEl = need("#player-bottom");
    this.statusEl = need("#game-status");
    this.thinkingEl = need("#thinking-badge");
    this.resultEl = need("#result-banner");
    this.basicPanelEl = need("#basic-panel");
    this.actionsPanelEl = need("#actions-panel");
    this.movesPanelEl = need("#moves-panel");
    this.analysisPanelEl = need("#analysis-panel");
    this.calibrationPanelEl = need("#calibration-panel");
    this.evalBarEl = need("#eval-bar");
    this.evalWhiteEl = need("#eval-white");
    this.toastEl = need("#toast");
    this.pgnModalEl = need("#pgn-modal");
    this.pgnTextEl = need("#pgn-text") as HTMLTextAreaElement;
    this.modeBadgeEl = need("#game-mode-badge");
    this.sidebarToggleEl = need("#sidebar-toggle") as HTMLButtonElement;
  }

  private bindEvents(): void {
    this.container.addEventListener("click", (event) => {
      const target = event.target as HTMLElement | null;
      if (!target) return;
      const action = target.closest<HTMLElement>("[data-action]")?.dataset.action;
      if (action === "switch-mode") {
        this.callbacks.onSwitchMode();
        return;
      }
      if (action === "back-title") {
        this.callbacks.onBackTitle();
        return;
      }
      if (target.closest("#sidebar-toggle")) {
        this.sidebarCollapsed = !this.sidebarCollapsed;
        try {
          window.localStorage.setItem(
            "mss.sidebarCollapsed",
            this.sidebarCollapsed ? "1" : "0",
          );
        } catch {
          // ignore storage errors
        }
        this.applySidebarState();
        return;
      }
      if (target.closest("#pgn-close") || target === this.pgnModalEl) {
        this.pgnModalEl.classList.add("hidden");
        return;
      }
      if (target.closest("#pgn-copy")) {
        void this.copyPgn();
        return;
      }
      if (target.closest("#pgn-download")) {
        this.downloadPgn();
        return;
      }
      const clockBtn = target.closest<HTMLButtonElement>("button[data-clock-action]");
      if (clockBtn) {
        if (clockBtn.disabled) return;
        const clockAction = clockBtn.dataset.clockAction;
        if (clockAction === "confirm-move") {
          void this.performAction({ type: "confirm_move" });
        } else if (clockAction === "cancel-move") {
          void this.performAction({ type: "cancel_move" });
        }
        return;
      }
      const toolBtn = target.closest<HTMLButtonElement>("button[data-tool]");
      if (toolBtn && !toolBtn.disabled) {
        void this.handleToolbarAction(toolBtn.dataset.tool ?? "");
        return;
      }
      if (target.closest("[data-open-pgn]")) {
        void this.openPgn();
        return;
      }
      const replayBtn = target.closest<HTMLButtonElement>("[data-replay]");
      if (replayBtn && !replayBtn.disabled) {
        this.handleReplayControl(replayBtn.dataset.replay ?? "");
        return;
      }
      const cell = target.closest<HTMLElement>("[data-ply]");
      if (cell) {
        const ply = Number(cell.dataset.ply);
        const total = this.session.state.moves.length;
        if (Number.isFinite(ply) && ply >= 1 && ply <= total) {
          this.replayPly = ply;
          this.selectedSquare = null;
          this.pendingPromotion = null;
          this.hidePromotion();
          this.renderState();
        }
        return;
      }
      const squareEl = target.closest<HTMLElement>(".square");
      const square = squareEl?.dataset.square;
      if (square) this.handleSquareClick(square);
    });

    this.promoEl.addEventListener("click", (event) => {
      const target = event.target as HTMLElement | null;
      const choice = target?.closest<HTMLElement>("[data-promotion]");
      const promotion = choice?.dataset.promotion;
      if (!promotion) return;
      this.commitPromotion(promotion);
    });

    window.addEventListener("keydown", this.keydownHandler);

    this.analysisPanelEl.addEventListener("change", (event) => {
      const target = event.target as HTMLInputElement | null;
      if (target?.id === "show-annotations") {
        this.showAnnotations = target.checked;
        try {
          window.localStorage.setItem("mss.showAnnotations", this.showAnnotations ? "1" : "0");
        } catch {
          // ignore storage errors
        }
        this.renderState();
      }
    });

    this.calibrationPanelEl.addEventListener("input", (event) => {
      const target = event.target as HTMLInputElement | null;
      if (!target) return;
      if (target.dataset.calField === "skill_level") {
        const color = target.dataset.calColor ?? "";
        const label = this.calibrationPanelEl.querySelector<HTMLElement>(
          `[data-cal-skill-label="${color}"]`,
        );
        if (label) label.textContent = target.value;
      }
    });

    this.calibrationPanelEl.addEventListener("click", (event) => {
      const target = event.target as HTMLElement | null;
      const button = target?.closest<HTMLButtonElement>("[data-calibrate-apply]");
      if (!button) return;
      const color = button.dataset.calibrateApply as SideColor | undefined;
      if (color !== "white" && color !== "black") return;
      void this.applyCalibration(color);
    });
  }

  private applySidebarState(): void {
    this.layoutEl.classList.toggle("sidebar-collapsed", this.sidebarCollapsed);
    this.sidebarToggleEl.textContent = this.sidebarCollapsed ? "展开侧栏" : "折叠侧栏";
  }

  private async applyCalibration(color: SideColor): Promise<void> {
    const panel = this.calibrationPanelEl;
    const read = (field: string): string | null => {
      const el = panel.querySelector<HTMLInputElement>(
        `[data-cal-color="${color}"][data-cal-field="${field}"]`,
      );
      return el ? el.value : null;
    };
    const strength: Record<string, unknown> = { color };
    const targetElo = read("target_elo");
    if (targetElo !== null) {
      strength.target_elo = targetElo.trim() === "" ? null : Number(targetElo);
    }
    const skill = read("skill_level");
    if (skill !== null) strength.skill_level = Number(skill);
    const depth = read("depth");
    if (depth !== null) strength.depth = Number(depth);
    const timeLimit = read("time_limit");
    if (timeLimit !== null) strength.time_limit = Number(timeLimit);
    const ok = await this.performAction({ type: "set_strength", strength });
    if (ok) this.toast("引擎棋力参数已更新", "info");
  }

  private handleReplayControl(action: string): void {
    if (this.animationInProgress) return;
    const total = this.session.state.moves.length;
    if (total === 0) return;
    const current = this.replayPly ?? total;
    if (action === "first") this.replayPly = 0;
    else if (action === "prev") this.replayPly = Math.max(0, current - 1);
    else if (action === "next") this.replayPly = Math.min(total, Math.max(0, current + 1));
    else if (action === "last") this.replayPly = total;
    else if (action === "current") this.replayPly = null;
    this.selectedSquare = null;
    this.pendingPromotion = null;
    this.hidePromotion();
    this.renderState();
  }

  private async openPgn(): Promise<void> {
    const ok = await this.performAction({ type: "pgn" });
    if (ok && this.session) {
      this.pgnText = this.session.state.pgn || "";
      this.pgnTextEl.value = this.pgnText;
      this.pgnModalEl.classList.remove("hidden");
    }
  }

  private updateSession(view: SessionView, allowReset = false): void {
    if (this.destroyed || !view.state) return;
    if (view.session_id !== this.session.session_id) return;
    const prev = this.session.state;
    if (allowReset) {
      this.clearAnimationTimer();
      this.deferredView = null;
    } else {
      if (this.animationInProgress) {
        // Keep the current move animation intact; apply the newest snapshot
        // once the piece has landed (e.g. an engine reply arriving while the
        // human move is still animating). Ignore stale responses that would
        // roll back a newer snapshot (for example a delayed action response
        // arriving after the engine's reply SSE event).
        const reference = this.deferredView ?? this.session;
        if (view.state.moves.length < reference.state.moves.length) return;
        if (reference.state.game_over && !view.state.game_over) return;
        this.deferredView = view;
        return;
      }
      if (view.state.moves.length < prev.moves.length) return;
      if (prev.game_over && !view.state.game_over) return;
    }
    const fenChanged = view.state.fen !== prev.fen;
    const movesChanged = view.state.moves.length !== prev.moves.length;
    const wasOver = prev.game_over;
    const newMoves =
      !allowReset && view.state.moves.length > prev.moves.length
        ? view.state.moves.slice(prev.moves.length)
        : [];
    let animation: BoardAnimation | null = null;
    if (!allowReset && fenChanged && view.state.moves.length > prev.moves.length) {
      animation = this.buildAnimation(prev, view.state);
    }
    if (newMoves.length > 0) {
      const lastMove = newMoves[newMoves.length - 1];
      const sound: "move" | "capture" | "check" | "end" = view.state.game_over
        ? "end"
        : lastMove.check
          ? "check"
          : lastMove.capture
            ? "capture"
            : "move";
      playBoardSound(sound, this.boardSoundEnabled);
      announceBoardMove(
        newMoves.map((move) => moveAnnouncement(move)).join("，"),
        this.moveAnnounceEnabled,
      );
    } else if (view.state.game_over && !wasOver && !allowReset) {
      playBoardSound("end", this.boardSoundEnabled);
    }
    if (fenChanged) {
      this.selectedSquare = null;
      this.pendingPromotion = null;
      this.hidePromotion();
      if (movesChanged) this.replayPly = null;
    }
    this.session = view;
    if (allowReset) {
      this.pendingAnimation = null;
      this.replayPly = null;
    } else if (animation) {
      this.pendingAnimation = animation;
    }
    this.renderState();
    if (animation) {
      this.scheduleAnimationEnd(animation.duration ?? this.animationDurationMs);
    }
    if (view.state.game_over && !wasOver) {
      this.callbacks.onGameOver();
    }
  }

  private buildAnimation(prev: ChessSnapshot, next: ChessSnapshot): BoardAnimation | null {
    if (this.animationDurationMs <= 0) return null;
    if (
      typeof window !== "undefined" &&
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches
    ) {
      return null;
    }
    const previousMoves = prev.moves;
    const nextMoves = next.moves;
    if (nextMoves.length <= previousMoves.length) return null;
    for (let i = 0; i < previousMoves.length; i += 1) {
      if (previousMoves[i].uci !== nextMoves[i].uci) return null;
    }
    const working = new Map<string, { color: SideColor; type: string }>();
    for (const piece of prev.pieces) {
      working.set(piece.square, { color: piece.color, type: piece.type });
    }
    const moves: BoardAnimationMove[] = [];
    const captures: BoardAnimationCapture[] = [];
    for (const record of nextMoves.slice(previousMoves.length)) {
      const fromPiece = working.get(record.from);
      const fallbackPiece = next.pieces.find((piece) => piece.square === record.to);
      const piece = fromPiece ?? {
        color: record.color,
        type: fallbackPiece?.type ?? record.promotion ?? "p",
      };
      const isCastle =
        piece.type === "k" &&
        record.from[1] === record.to[1] &&
        Math.abs(fileIndex(record.to) - fileIndex(record.from)) === 2;
      moves.push({
        from: record.from,
        to: record.to,
        color: record.color,
        type: piece.type,
      });
      working.delete(record.from);
      const captureSquare = record.capture_square
        ? record.capture_square
        : record.capture
          ? record.to
          : null;
      if (captureSquare) {
        const victim = working.get(captureSquare);
        if (victim) {
          captures.push({
            square: captureSquare,
            color: victim.color,
            type: victim.type,
          });
        }
        working.delete(captureSquare);
      }
      working.set(record.to, {
        color: record.color,
        type: record.promotion ?? piece.type,
      });
      if (isCastle) {
        const rank = record.from[1];
        const kingSide = fileIndex(record.to) > fileIndex(record.from);
        const rookFrom = `${kingSide ? "h" : "a"}${rank}`;
        const rookTo = `${kingSide ? "f" : "d"}${rank}`;
        moves.push({
          from: rookFrom,
          to: rookTo,
          color: record.color,
          type: "r",
        });
        working.delete(rookFrom);
        working.set(rookTo, { color: record.color, type: "r" });
      }
    }
    if (moves.length === 0) return null;
    const hasPromotion = nextMoves
      .slice(previousMoves.length)
      .some((move) => Boolean(move.promotion));
    return {
      moves,
      captures,
      duration: this.animationDurationMs + (hasPromotion ? 60 : 0),
    };
  }

  private async performAction(action: Record<string, unknown>): Promise<boolean> {
    if (!this.session || this.mutationInFlight) return false;
    this.mutationInFlight = true;
    try {
      const view = await sendAction(this.session.session_id, action);
      const resetView =
        action.type === "rematch" ||
        action.type === "undo" ||
        action.type === "cancel_move";
      this.updateSession(view, resetView);
      return true;
    } catch (error) {
      this.toast((error as Error).message, "error");
      return false;
    } finally {
      this.mutationInFlight = false;
    }
  }

  private async sendMove(from: string, to: string, promotion?: string): Promise<void> {
    const payload: Record<string, unknown> = { type: "move", from, to };
    if (promotion) payload.promotion = promotion;
    if (!this.autoConfirmMove) payload.defer = true;
    await this.performAction(payload);
  }

  private async tickClock(): Promise<void> {
    if (this.destroyed || !this.session || this.tickInFlight || this.mutationInFlight) return;
    const state = this.session.state;
    if (
      !state.clock.enabled ||
      !state.clock.running ||
      state.game_over ||
      state.paused
    ) {
      return;
    }
    this.tickInFlight = true;
    const sessionId = this.session.session_id;
    const prevFen = state.fen;
    const wasOver = state.game_over;
    try {
      const view = await sendAction(sessionId, { type: "clock_tick" });
      if (this.destroyed || !this.session || this.session.session_id !== sessionId) return;
      if (view.state.moves.length < this.session.state.moves.length) return;
      if (view.state.fen !== prevFen || (view.state.game_over && !wasOver)) {
        this.updateSession(view);
      } else {
        this.session = view;
        this.updateClockDisplay();
        this.updateThinkingDisplay();
      }
    } catch {
      // Clock ticks are best-effort; a later action will resync.
    } finally {
      this.tickInFlight = false;
    }
  }

  private handleSquareClick(square: string): void {
    if (!this.session) return;
    if (this.animationInProgress) return;
    if (this.replayPly !== null) return;
    const state = this.session.state;
    if (
      state.game_over ||
      state.engine_thinking ||
      state.paused ||
      state.pending_move ||
      this.pendingPromotion
    ) {
      return;
    }
    if (this.selectedSquare === square) {
      this.selectedSquare = null;
      this.renderBoardOnly();
      return;
    }
    if (this.selectedSquare) {
      const candidates = state.legal.filter(
        (move) => move.from === this.selectedSquare && move.to === square,
      );
      if (candidates.length > 0) {
        if (candidates.length > 1 && candidates.every((move) => move.promotion)) {
          this.pendingPromotion = { from: this.selectedSquare, to: square, color: state.turn };
          renderPromotion(this.promoEl, state.turn, square, state.flipped);
          return;
        }
        const move = candidates[0];
        const from = this.selectedSquare;
        this.selectedSquare = null;
        void this.sendMove(from, square, move.promotion ?? undefined);
        return;
      }
    }
    if (state.legal.some((move) => move.from === square)) {
      this.selectedSquare = square;
      this.renderBoardOnly();
    } else {
      this.selectedSquare = null;
      this.renderBoardOnly();
    }
  }

  private hidePromotion(): void {
    this.promoEl.classList.add("hidden");
    this.promoEl.innerHTML = "";
  }

  private commitPromotion(promotion: string): void {
    const pending = this.pendingPromotion;
    if (!pending) return;
    this.pendingPromotion = null;
    this.hidePromotion();
    void this.sendMove(pending.from, pending.to, promotion);
  }

  private async handleToolbarAction(tool: string): Promise<void> {
    if (!this.session) return;
    const state = this.session.state;
    if (this.replayPly !== null && tool !== "pgn" && tool !== "flip" && tool !== "rematch") {
      return;
    }
    if (tool === "flip") {
      await this.performAction({ type: "flip" });
    } else if (tool === "undo") {
      await this.performAction({ type: "undo" });
    } else if (tool === "pause") {
      await this.performAction({ type: state.paused ? "resume" : "pause" });
    } else if (tool === "hint") {
      await this.performAction({ type: "hint" });
    } else if (tool === "pgn") {
      await this.openPgn();
    } else if (tool === "draw") {
      const ok = await this.performAction({ type: "offer_draw" });
      if (ok && this.session && !this.session.state.game_over) {
        if (this.session.state.external) {
          this.toast("已向 Lichess 对手发出和棋请求", "info");
        } else {
          this.toast("对手拒绝了和棋请求", "warning");
        }
      }
    } else if (tool === "resign") {
      const resignColor = this.resolveResignColor();
      if (!resignColor) return;
      if (!window.confirm(`确定要让${sideLabel(resignColor)}认输吗？`)) return;
      await this.performAction({ type: "resign", color: resignColor });
    } else if (tool === "rematch") {
      if (state.external) {
        this.callbacks.onReselectSetup();
        return;
      }
      if (state.mode === "sandbox") {
        // Sandbox rematch returns to the setup page so both sides, engines,
        // strength, time control and starting FEN can be changed before the
        // next game.
        this.callbacks.onReselectSandbox();
        return;
      }
      const ok = await this.performAction({ type: "rematch" });
      if (ok) this.toast("新对局已开始", "info");
    }
  }

  private resolveResignColor(): SideColor | null {
    if (!this.session) return null;
    const state = this.session.state;
    if (state.game_over) return null;
    if (state.external) return state.player_color;
    if (state.mode === "career") return state.player_color;
    const humanColors = (["white", "black"] as const).filter(
      (color) => state.players[color]?.kind === "human",
    );
    if (humanColors.length === 0) return null;
    if (humanColors.includes(state.turn)) return state.turn;
    return humanColors[0];
  }

  private annotationsAllowed(state: ChessSnapshot): boolean {
    if (!this.showAnnotations) return false;
    if (state.mode === "career" && !state.game_over) return false;
    return true;
  }

  private renderState(): void {
    if (this.destroyed || !this.session) return;
    this.renderBoardOnly();
    this.renderPlayers();
    this.updateStatus();
    this.renderBasicPanel();
    this.renderActionsPanel();
    this.renderResult();
    this.renderMovesPanel();
    this.renderAnalysisPanel();
    this.renderCalibrationPanel();
    this.updateThinkingDisplay();
  }

  private replayIndex(): number | null {
    if (this.replayPly === null) return null;
    const total = this.session.state.moves.length;
    if (total === 0) return null;
    return Math.max(0, Math.min(this.replayPly, total));
  }

  private renderBasicPanel(): void {
    const state = this.session.state;
    const baseModeLabel =
      state.mode === "career"
        ? state.career_mode === "ranked"
          ? "生涯 · 排位"
          : "生涯 · 休闲"
        : "自由模式（沙盒）";
    const modeLabel = state.external
      ? `${state.mode === "career" ? "生涯" : "自由模式"} · Lichess 外部对弈`
      : baseModeLabel;
    this.modeBadgeEl.textContent = modeLabel;
    const timeLabel =
      state.time_mode === "realtime"
        ? `${state.clock.minutes}+${state.clock.increment}`
        : "不限时";
    let detail = "";
    if (state.external) {
      const white = state.players.white;
      const black = state.players.black;
      detail = `
        <div class="kv"><span>白方</span><b>${escapeHtml(white?.name ?? "白方")}${
          white?.rating ? `（${white.rating}）` : ""
        }</b></div>
        <div class="kv"><span>黑方</span><b>${escapeHtml(black?.name ?? "黑方")}${
          black?.rating ? `（${black.rating}）` : ""
        }</b></div>
        <div class="kv"><span>你的执子</span><b>${sideLabel(state.player_color)}</b></div>
        <div class="kv"><span>Lichess 对局</span><b>${escapeHtml(
          state.external_game_id ?? "—",
        )}</b></div>
        ${
          state.mode === "career"
            ? `<div class="kv"><span>当前等级分</span><b>${state.rating ?? state.career.rating}</b></div>`
            : ""
        }
      `;
    } else if (state.mode === "career") {
      const opponentColor =
        state.engine_color ?? otherColor(state.player_color);
      const opponentName = state.players[opponentColor]?.name ?? "引擎";
      detail = `
        <div class="kv"><span>对手</span><b>${escapeHtml(opponentName)}</b></div>
        <div class="kv"><span>执子</span><b>${sideLabel(state.player_color)}</b></div>
        <div class="kv"><span>对手棋力</span><b>${
          state.career_mode === "ranked"
            ? `随等级分（${state.opponent_rating ?? "—"}）`
            : `参考等级分 ${state.opponent_rating ?? "—"}`
        }</b></div>
        ${
          state.mode === "career"
            ? `<div class="kv"><span>当前等级分</span><b>${state.rating ?? state.career.rating}</b></div>`
            : ""
        }
      `;
    } else {
      detail = `
        <div class="kv"><span>白方</span><b>${escapeHtml(state.players.white?.name ?? "白方")}</b></div>
        <div class="kv"><span>黑方</span><b>${escapeHtml(state.players.black?.name ?? "黑方")}</b></div>
      `;
    }
    this.basicPanelEl.innerHTML = `
      <div class="panel-head"><h2>对局信息</h2><span class="badge accent">${modeLabel}</span></div>
      ${detail}
      <div class="kv"><span>时间控制</span><b>${escapeHtml(timeLabel)}</b></div>
    `;
  }

  private renderActionsPanel(): void {
    const state = this.session.state;
    const replaying = this.replayIndex() !== null;
    const hasHuman = (["white", "black"] as const).some(
      (color) => state.players[color]?.kind === "human",
    );
    const external = Boolean(state.external);
    const sandbox = state.mode === "sandbox" && !external;
    const pending = Boolean(state.pending_move);
    const canUndo =
      !external &&
      !replaying &&
      !state.game_over &&
      !state.engine_thinking &&
      !state.paused &&
      !pending &&
      state.moves.length > 0;
    const canDraw =
      !replaying &&
      !state.game_over &&
      !state.engine_thinking &&
      !state.paused &&
      !pending &&
      hasHuman;
    const canResign = !replaying && !state.game_over && hasHuman;
    const canHint =
      sandbox &&
      !replaying &&
      !state.game_over &&
      !state.engine_thinking &&
      !state.paused &&
      !pending;
    const canPause = sandbox && !replaying && !state.game_over && !pending;
    const canRematch = sandbox || state.game_over;
    this.actionsPanelEl.innerHTML = `
      <div class="panel-head"><h2>操作</h2></div>
      <div class="action-grid">
        <button type="button" class="secondary" data-tool="undo" ${
          canUndo ? "" : "disabled"
        }>悔棋</button>
        <button type="button" class="secondary" data-tool="draw" ${
          canDraw ? "" : "disabled"
        }>请和</button>
        <button type="button" class="danger" data-tool="resign" ${
          canResign ? "" : "disabled"
        }>认输</button>
        ${sandbox ? `<button type="button" class="secondary" data-tool="hint" ${
          canHint ? "" : "disabled"
        }>提示</button>` : ""}
        ${sandbox ? `<button type="button" class="secondary" data-tool="pause" ${
          canPause ? "" : "disabled"
        }>${state.paused ? "继续" : "暂停"}</button>` : ""}
        <button type="button" class="secondary" data-tool="flip">翻转棋盘</button>
        ${
          canRematch
            ? `<button type="button" class="primary action-wide" data-tool="rematch">${
                external ? "返回对局设置" : "开始下一局"
              }</button>`
            : ""
        }
      </div>
      ${
        external
          ? `<div class="muted small panel-note">Lichess 外部对弈：走子与认输通过 Board API 提交，对手走子会自动同步；不支持本地悔棋/提示/暂停。</div>`
          : state.mode === "career" && !state.game_over
            ? `<div class="muted small panel-note">生涯模式：对局结束后可开始下一局、查看引擎分析与回放评注。</div>`
            : ""
      }
    `;
  }

  private renderIdleBoard(): void {
    this.lastBoardSignature = null;
    renderIdleBoard(this.boardEl);
  }

  private outcomeBadgesFor(
    state: ChessSnapshot,
    pieces: ChessSnapshot["pieces"],
  ): Array<{ symbol: string; square: string | null }> {
    if (!state.game_over || !state.outcome) return [];
    const kings = kingsFromPieces(pieces);
    if (state.outcome.winner) {
      if (state.outcome.reason !== "checkmate") return [];
      const mated = otherColor(state.outcome.winner);
      return [{ symbol: "#", square: kings[mated] }];
    }
    if (state.outcome.draw) {
      const badges: Array<{ symbol: string; square: string | null }> = [];
      if (kings.white) badges.push({ symbol: "=", square: kings.white });
      if (kings.black) badges.push({ symbol: "=", square: kings.black });
      return badges;
    }
    return [];
  }

  private buildBoardView(animation: BoardAnimation | null): BoardView {
    const state = this.session.state;
    const total = state.moves.length;
    const replay = this.replayIndex();
    const showAnnotations = this.annotationsAllowed(state);
    let pieces = state.pieces;
    const flipped = state.flipped;
    let legal = state.legal;
    let selected = this.selectedSquare;
    const lastMoveSource = state.pending_move ?? state.last_move;
    let lastMove: { from: string; to: string } | null = lastMoveSource
      ? { from: lastMoveSource.from, to: lastMoveSource.to }
      : null;
    let hint: BoardView["hint"] = null;
    let replayArrow: BoardView["replayArrow"] = null;
    let captureSquare: string | null = null;
    let checkSquare: string | null = null;
    let annotation: BoardView["annotation"] = null;
    let outcomeBadges: BoardView["outcomeBadges"] = [];
    let interactive = true;

    if (replay !== null) {
      interactive = false;
      legal = [];
      selected = null;
      hint = null;
      if (replay === 0) {
        pieces = piecesFromFen(state.start_fen);
        lastMove = null;
        checkSquare = null;
        if (state.game_over && total === 0) outcomeBadges = this.outcomeBadgesFor(state, pieces);
      } else {
        const move = state.moves[replay - 1];
        pieces = piecesFromFen(move.fen);
        lastMove = { from: move.from, to: move.to };
        replayArrow = { from: move.from, to: move.to, kind: "replay" };
        captureSquare = move.capture ? (move.capture_square ?? move.to) : null;
        if (move.check) {
          const turn = move.fen.split(" ")[1] === "b" ? "black" : "white";
          checkSquare = kingsFromPieces(pieces)[turn];
        }
        if (showAnnotations && move.annotation && move.annotation.symbol) {
          annotation = {
            symbol: move.annotation.symbol,
            category: move.annotation.category,
            square: move.to,
          };
        }
        if (replay === total && state.game_over) {
          outcomeBadges = this.outcomeBadgesFor(state, pieces);
        }
      }
    } else {
      if (state.in_check || state.check) {
        checkSquare = kingsFromPieces(state.pieces)[state.turn];
      }
      if (state.pending_move?.capture) {
        captureSquare = state.pending_move.capture_square ?? state.pending_move.to;
      } else if (state.last_move?.capture) {
        captureSquare = state.last_move.capture_square ?? state.last_move.to;
      }
      if (state.hint && state.hint_allowed) {
        hint = { from: state.hint.from, to: state.hint.to, kind: "hint" };
      }
      if (showAnnotations && state.last_move?.annotation && state.last_move.annotation.symbol) {
        annotation = {
          symbol: state.last_move.annotation.symbol,
          category: state.last_move.annotation.category,
          square: state.last_move.to,
        };
      }
      outcomeBadges = this.outcomeBadgesFor(state, state.pieces);
    }

    return {
      pieces,
      flipped,
      selected,
      legal,
      lastMove,
      hint,
      hintSquare: null,
      replayArrow,
      captureSquare,
      checkSquare,
      annotation,
      outcomeBadges,
      animation,
      interactive,
    };
  }

  private boardSignature(view: BoardView): string {
    return JSON.stringify({
      pieces: view.pieces,
      flipped: view.flipped,
      selected: view.selected,
      legal: view.legal,
      lastMove: view.lastMove,
      hint: view.hint,
      replayArrow: view.replayArrow,
      captureSquare: view.captureSquare,
      checkSquare: view.checkSquare,
      annotation: view.annotation,
      outcomeBadges: view.outcomeBadges,
      interactive: view.interactive,
    });
  }

  private renderBoardOnly(): void {
    if (!this.session) {
      this.renderIdleBoard();
      return;
    }
    const animation = this.pendingAnimation;
    const view = this.buildBoardView(animation);
    const signature = this.boardSignature(view);
    if (!animation && signature === this.lastBoardSignature) return;
    // Never replace the board mid-animation for a non-move update (selection,
    // clock tick, etc.); the board update is applied after landing instead.
    if (!animation && this.animationInProgress) return;
    this.lastBoardSignature = signature;
    this.pendingAnimation = null;
    renderBoard(this.boardEl, view);
  }

  private annotationSummaryHtml(): string {
    const state = this.session.state;
    const moves = state.moves;
    if (moves.length === 0) return "";
    if (state.mode === "career" && !state.game_over) {
      return `<div class="muted small">生涯模式对局结束后可查看回放评注。</div>`;
    }
    if (!this.showAnnotations) {
      return `<div class="muted small">已隐藏着法标注（可勾选显示）。</div>`;
    }
    const replay = this.replayIndex();
    let move: MoveRecord | null = null;
    if (replay !== null) {
      if (replay > 0) move = moves[replay - 1] ?? null;
    } else {
      move = moves[moves.length - 1] ?? null;
    }
    if (!move) return "";
    const ann = move.annotation;
    if (!ann) {
      return `<div class="muted small">${escapeHtml(move.san)} · 等待引擎评估…</div>`;
    }
    if (!ann.symbol) {
      return `<div class="annotation-current normal">${escapeHtml(move.san)} · 一般</div>`;
    }
    const label = ANNOTATION_LABELS[ann.category] ?? ann.category;
    const color = annotationColor(ann.category);
    const delta =
      ann.delta_cp !== null && Math.abs(ann.delta_cp) < 1000
        ? `（${ann.delta_cp >= 0 ? "+" : ""}${(ann.delta_cp / 100).toFixed(2)}）`
        : "";
    return `<div class="annotation-current" style="color:${color}">${escapeHtml(move.san)} ${escapeHtml(
      ann.symbol,
    )} ${escapeHtml(label)}${escapeHtml(delta)}</div>`;
  }

  private annotationLegendHtml(): string {
    const entries: Array<[string, string]> = [
      ["brilliant", "!!"],
      ["good", "!"],
      ["inaccuracy", "?!"],
      ["mistake", "?"],
      ["blunder", "??"],
    ];
    return entries
      .map(
        ([category, symbol]) =>
          `<span class="legend-item" title="${ANNOTATION_LABELS[category] ?? category}"><i class="legend-dot" style="background:${annotationColor(
            category,
          )}"></i>${symbol} ${ANNOTATION_LABELS[category] ?? category}</span>`,
      )
      .join("");
  }

  private renderAnalysisPanel(): void {
    const state = this.session.state;
    const allowed = state.analysis_allowed ?? (state.mode !== "career" || state.game_over);
    this.evalBarEl.classList.toggle("hidden", !allowed);
    if (!allowed) {
      this.analysisPanelEl.innerHTML = "";
      this.evalBarEl.classList.remove("flipped");
      return;
    }
    const replay = this.replayIndex();
    let evalPct = 50;
    let evalText = "—";
    let analysisHtml = "";
    if (replay !== null) {
      analysisHtml = `<div class="muted small">回放模式 · 第 ${replay} / ${state.moves.length} 步（点击“回到当前”退出）</div>`;
    } else if (!this.options.analysis?.enabled) {
      analysisHtml = `<div class="muted small">未检测到 Stockfish，实时分析不可用。</div>`;
    } else if (state.analysis?.error) {
      analysisHtml = `<div class="muted small">分析不可用：${escapeHtml(state.analysis.error)}</div>`;
    } else if (state.analysis?.score) {
      const score = state.analysis.score;
      if (score.type === "mate") {
        evalPct = score.value > 0 ? 100 : 0;
        evalText = `#${score.value > 0 ? "+" : ""}${score.value}`;
      } else {
        const cp = score.value;
        const prob = 100 / (1 + Math.exp(-0.00368 * cp));
        evalPct = Math.max(3, Math.min(97, prob));
        evalText = formatCp(cp);
      }
      const depth =
        state.analysis.depth !== null && state.analysis.depth !== undefined
          ? `深度 ${state.analysis.depth}`
          : "";
      const pv = (state.analysis.pv_san ?? []).slice(0, 8).join(" ");
      const nodes =
        state.analysis.nodes !== null && state.analysis.nodes !== undefined
          ? ` · ${state.analysis.nodes.toLocaleString()} 节点`
          : "";
      analysisHtml = `
        <div class="analysis-score-row">
          <span class="eval-score">${escapeHtml(evalText)}</span>
          <span class="muted small">${escapeHtml(depth)}${escapeHtml(nodes)}</span>
        </div>
        ${
          state.analysis.terminal
            ? `<div class="muted small">当前局面已结束。</div>`
            : pv
              ? `<div class="pv-line">${escapeHtml(pv)}</div>`
              : `<div class="muted small">暂无主要变化。</div>`
        }
      `;
    } else {
      analysisHtml =
        state.mode === "career"
          ? `<div class="muted small">正在计算对局评估与回放评注…</div>`
          : `<div class="muted small">正在计算局面评估…</div>`;
    }
    this.evalBarEl.classList.toggle("flipped", state.flipped);
    this.evalWhiteEl.style.height = `${evalPct}%`;
    this.evalBarEl.title = `局面评估：${evalText}（白方视角）`;
    const title =
      state.mode === "career" ? "对局分析（对局已结束）" : "引擎分析";
    const careerNote =
      state.mode === "career"
        ? `<div class="info-box compact">生涯对局已结束：可查看引擎分析、回放棋谱与着法评注。</div>`
        : "";
    this.analysisPanelEl.innerHTML = `
      <div class="panel-head">
        <h2>${title}</h2>
        <span class="muted small">${escapeHtml(evalText)}</span>
      </div>
      ${careerNote}
      ${analysisHtml}
      <div class="annotation-current-wrap">${this.annotationSummaryHtml()}</div>
      <div class="legend-row">${this.annotationLegendHtml()}</div>
      <label class="checkbox-row"><input type="checkbox" id="show-annotations" ${
        this.showAnnotations ? "checked" : ""
      } /> 显示着法评注</label>
    `;
  }

  private renderCalibrationPanel(): void {
    const state = this.session.state;
    if (state.mode !== "sandbox" || state.external) {
      this.calibrationPanelEl.innerHTML = "";
      return;
    }
    const engineColors = (["white", "black"] as const).filter(
      (color) => state.players[color]?.kind !== "human",
    );
    if (engineColors.length === 0) {
      this.calibrationPanelEl.innerHTML = `
        <div class="panel-head"><h2>引擎棋力校对</h2></div>
        <div class="muted small">双方均为人类玩家，没有需要校对的引擎。</div>
      `;
      return;
    }
    const sections = engineColors
      .map((color) => {
        const info = state.players[color];
        const record = this.engineById(info?.id ?? "");
        if (!info) return "";
        const strength = {
          ...(record?.strength ?? {}),
          ...(info.strength ?? {}),
        };
        const isUci = record?.kind === "uci" || info.kind === "uci";
        const targetElo =
          strength.target_elo === null || strength.target_elo === undefined
            ? ""
            : String(strength.target_elo);
        const skill = Number(strength.skill_level ?? 20);
        const depth = Number(strength.depth ?? 0);
        const timeLimit = Number(strength.time_limit ?? 0.8);
        return `
          <div class="calibration-side">
            <div class="engine-main">
              <strong>${sideLabel(color)} · ${escapeHtml(info.name ?? info.id)}</strong>
              <span class="badge">${isUci ? "UCI" : "内置"}</span>
            </div>
            ${
              isUci
                ? `<div class="field compact">
                     <label>目标等级分（UCI_Elo）</label>
                     <input type="number" min="400" max="3500" step="10" value="${escapeHtml(
                       targetElo,
                     )}" placeholder="留空 = 满棋力" data-cal-color="${color}" data-cal-field="target_elo" />
                   </div>`
                : ""
            }
            <div class="field compact">
              <label>每步限时（秒）</label>
              <input type="number" min="0.05" max="30" step="0.05" value="${timeLimit}" data-cal-color="${color}" data-cal-field="time_limit" />
            </div>
            <div class="field compact">
              <label>搜索深度（0 = 自动）</label>
              <input type="number" min="0" max="30" step="1" value="${depth}" data-cal-color="${color}" data-cal-field="depth" />
            </div>
            ${
              isUci
                ? `<div class="field compact">
                     <label>Skill Level <span data-cal-skill-label="${color}">${skill}</span></label>
                     <input type="range" min="0" max="20" step="1" value="${skill}" data-cal-color="${color}" data-cal-field="skill_level" />
                   </div>`
                : `<div class="muted small">内置引擎仅搜索深度影响棋力。</div>`
            }
            <button type="button" class="small" data-calibrate-apply="${color}">应用棋力</button>
          </div>
        `;
      })
      .join("");
    this.calibrationPanelEl.innerHTML = `
      <div class="panel-head"><h2>引擎棋力校对</h2><span class="muted small">仅沙盒</span></div>
      ${sections}
      <div class="muted small panel-note">完整引擎管理与等级分测定请前往“设置”。</div>
    `;
  }

  private updateThinkingDisplay(): void {
    const state = this.session.state;
    if (state.engine_thinking && !state.game_over) {
      this.thinkingEl.classList.remove("hidden");
      const side = state.players[state.turn]?.name ?? sideLabel(state.turn);
      this.thinkingEl.textContent = `${side} 思考中…`;
    } else {
      this.thinkingEl.classList.add("hidden");
    }
  }

  private renderPlayers(): void {
    const state = this.session.state;
    const bottomColor: SideColor = state.flipped ? "black" : "white";
    const topColor = otherColor(bottomColor);
    this.playerTopEl.classList.remove("hidden");
    this.playerBottomEl.classList.remove("hidden");
    this.playerTopEl.innerHTML = this.playerBarHtml(state, topColor);
    this.playerBottomEl.innerHTML = this.playerBarHtml(state, bottomColor);
  }

  private playerBarHtml(state: ChessSnapshot, color: SideColor): string {
    const info = state.players[color];
    const name = info?.name || (info?.kind === "human" ? "玩家" : sideLabel(color));
    const kindLabel = info?.kind === "human" ? "人类" : "引擎";
    const ratingText = state.external
      ? info?.rating
        ? `等级分 ${info.rating}`
        : ""
      : state.mode === "career" && color === state.engine_color
        ? `参考等级分 ${state.opponent_rating ?? info?.rating ?? "—"}`
        : state.mode === "career"
          ? `等级分 ${info?.rating ?? state.rating ?? "—"}`
          : info?.kind === "human"
            ? ""
            : `参考等级分 ${info?.rating ?? "—"}`;
    const opponent = otherColor(color);
    const capturedLetters = color === "white" ? state.captured.black : state.captured.white;
    const capturedGlyphs = capturedLetters
      .map(
        (letter) =>
          `<img class="captured-piece ${opponent}" src="${pieceImageSrc(
            opponent,
            letter.toLowerCase(),
          )}" alt="" draggable="false" />`,
      )
      .join("");
    const clock = state.clock.enabled
      ? `<div class="clock ${
          state.clock.turn === color && state.clock.running ? "active" : ""
        }" data-clock-color="${color}">${formatClock(
          color === "white" ? state.clock.white_ms : state.clock.black_ms,
        )}</div>`
      : "";
    const isTurn = state.turn === color && !state.game_over;
    const pendingColor = state.pending_move?.color ?? null;
    const pendingHere = pendingColor === color;
    const controls = `
      <div class="player-clock-area">
        ${clock}
        <div class="clock-actions">
          <button type="button" class="small primary" data-clock-action="confirm-move" data-clock-btn-color="${color}" ${
            pendingHere ? "" : "disabled"
          } title="${pendingHere ? "确认着子并停止本方棋钟" : "走子后点击确认"}">确认</button>
          <button type="button" class="small secondary" data-clock-action="cancel-move" data-clock-btn-color="${color}" ${
            pendingHere ? "" : "disabled"
          } title="${pendingHere ? "撤销尚未确认的着子（不算悔棋）" : "撤销尚未确认的着子"}">撤销</button>
        </div>
      </div>
    `;
    return `
      <div class="player-info ${isTurn ? "to-move" : ""}">
        <div class="player-name-row">
          <span class="side-dot ${color}"></span>
          <strong>${escapeHtml(name)}</strong>
          <span class="badge">${kindLabel}</span>
          ${ratingText ? `<span class="muted small">${escapeHtml(ratingText)}</span>` : ""}
        </div>
        <div class="captured-row">${capturedGlyphs}</div>
      </div>
      ${controls}
    `;
  }

  private updateClockDisplay(): void {
    const state = this.session.state;
    for (const color of ["white", "black"] as const) {
      const clockEl = this.container.querySelector<HTMLElement>(
        `[data-clock-color="${color}"]`,
      );
      if (clockEl) {
        clockEl.textContent = formatClock(
          color === "white" ? state.clock.white_ms : state.clock.black_ms,
        );
        clockEl.classList.toggle(
          "active",
          state.clock.turn === color && state.clock.running,
        );
      }
    }
    for (const strip of [this.playerTopEl, this.playerBottomEl]) {
      const info = strip.querySelector<HTMLElement>(".player-info");
      if (!info) continue;
      const dot = info.querySelector<HTMLElement>(".side-dot");
      const color = dot?.classList.contains("white") ? "white" : "black";
      info.classList.toggle("to-move", state.turn === color && !state.game_over);
    }
    this.updateClockButtons();
  }

  private updateClockButtons(): void {
    if (!this.session) return;
    const pendingColor = this.session.state.pending_move?.color ?? null;
    for (const color of ["white", "black"] as const) {
      const enabled = pendingColor === color;
      this.container
        .querySelectorAll<HTMLButtonElement>(
          `[data-clock-btn-color="${color}"]`,
        )
        .forEach((button) => {
          button.disabled = !enabled;
        });
    }
  }

  private updateStatus(): void {
    const state = this.session.state;
    const replay = this.replayIndex();
    if (replay !== null) {
      this.statusEl.textContent = `回放模式 · 第 ${replay} / ${state.moves.length} 步`;
      return;
    }
    if (state.game_over) {
      this.statusEl.textContent = this.resultHeadline(state);
      return;
    }
    if (state.paused) {
      this.statusEl.textContent = "已暂停";
      return;
    }
    if (state.pending_move) {
      const pending = state.pending_move;
      if (state.external) {
        this.statusEl.textContent = `${sideLabel(pending.color)} · 着子待确认（点击“确认”提交到 Lichess，或“撤销”取消）`;
        return;
      }
      this.statusEl.textContent = state.clock.enabled
        ? `${sideLabel(pending.color)} · 着子待确认（棋钟继续计时，点击“确认”后停钟）`
        : `${sideLabel(pending.color)} · 着子待确认（点击“确认”完成着子，或“撤销”取消）`;
      return;
    }
    if (state.engine_thinking) {
      const name = state.players[state.turn]?.name ?? "引擎";
      this.statusEl.textContent = `${sideLabel(state.turn)}（${name}）思考中…`;
      return;
    }
    let who: string;
    if (state.external) {
      who =
        state.turn === state.player_color
          ? `${sideLabel(state.turn)} · 你的回合（Lichess）`
          : `${sideLabel(state.turn)} · 等待 Lichess 对手走子`;
    } else {
      const sideInfo = state.players[state.turn];
      who =
        sideInfo?.kind === "human"
          ? `${sideLabel(state.turn)} · 你的回合`
          : `${sideLabel(state.turn)}走棋`;
    }
    let text = state.in_check ? `${who} · 将军!` : who;
    if (state.hint && state.hint_allowed) text += ` · 提示：${state.hint.san}`;
    this.statusEl.textContent = text;
  }

  private resultHeadline(state: ChessSnapshot): string {
    const outcome = state.outcome;
    if (!outcome) return state.result_text || "对局结束";
    const reason = reasonLabel(outcome.reason);
    if (outcome.draw || !outcome.winner) {
      return `和棋 · ${reason}`;
    }
    const winnerInfo = state.players[outcome.winner];
    const winnerName = winnerInfo?.name ?? sideLabel(outcome.winner);
    return `${sideLabel(outcome.winner)}胜（${winnerName}）· ${reason}`;
  }

  private renderResult(): void {
    const state = this.session.state;
    if (!state.game_over) {
      this.resultEl.classList.add("hidden");
      this.resultEl.innerHTML = "";
      return;
    }
    const headline = this.resultHeadline(state);
    let detail = "";
    const last = state.last_result;
    if (state.external) {
      const gameRef = state.external_game_id ? ` · 对局 ${state.external_game_id}` : "";
      if (state.mode === "career" && last) {
        const outcomeLabel =
          last.result === "win" ? "胜" : last.result === "loss" ? "负" : "和";
        if (state.career_mode === "ranked") {
          const delta = last.rating_delta;
          const sign = delta > 0 ? "+" : "";
          detail = `Lichess 外部对弈${gameRef} · 排位赛 · 结果：${outcomeLabel} · 等级分 ${
            last.rating_before ?? "—"
          } → ${last.rating_after ?? state.rating ?? "—"}（${sign}${delta}）`;
        } else {
          detail = `Lichess 外部对弈${gameRef} · 休闲赛 · 结果：${outcomeLabel} · 不改变等级分（已计入最近对局与统计）`;
        }
      } else {
        detail = `Lichess 外部对弈${gameRef} · 结果已从 Lichess 同步`;
      }
    } else if (state.mode === "career" && last) {
      const outcomeLabel =
        last.result === "win" ? "胜" : last.result === "loss" ? "负" : "和";
      if (state.career_mode === "ranked") {
        const delta = last.rating_delta;
        const sign = delta > 0 ? "+" : "";
        detail = `排位赛 · 结果：${outcomeLabel} · 等级分 ${last.rating_before ?? "—"} → ${
          last.rating_after ?? state.rating ?? "—"
        }（${sign}${delta}）`;
      } else {
        detail = `休闲赛 · 结果：${outcomeLabel} · 不改变等级分`;
      }
    } else {
      detail = "自由模式 · 自由对局";
    }
    const stats = last?.stats;
    let summary = "";
    if (stats) {
      summary = `<div class="result-detail">本局：${stats.moves ?? 0} 步着子 · 吃子 ${
        stats.captures ?? 0
      } · 被吃 ${stats.lost_pieces ?? 0} · 悔棋 ${stats.undos ?? 0}${
        stats.avg_cp_loss !== null && stats.avg_cp_loss !== undefined
          ? ` · 平均损失 ${Number(stats.avg_cp_loss).toFixed(1)} 厘兵`
          : ""
      }</div>`;
    }
    this.resultEl.classList.remove("hidden");
    this.resultEl.innerHTML = `
      <div class="result-title">${escapeHtml(headline)}</div>
      <div class="result-detail">${escapeHtml(detail)}</div>
      ${summary}
      <div class="muted small">${
        state.external
          ? state.mode === "career"
            ? "对局已计入生涯数据，可在右侧“返回对局设置”选择其他 Lichess 对局或本地对局。"
            : "可在右侧“返回对局设置”选择其他 Lichess 对局或本地对局。"
          : state.mode === "career"
            ? "对局已记录到生涯数据，可在右侧开始下一局或查看对局分析。"
            : "可在右侧“开始下一局”重新选择参数。"
      }</div>
    `;
  }

  private renderMovesPanel(): void {
    const state = this.session.state;
    const moves = state.moves;
    const annotationsVisible = this.annotationsAllowed(state);
    if (moves.length === 0) {
      this.movesPanelEl.innerHTML = `
        <div class="panel-head">
          <h2>棋谱</h2>
          <div class="panel-head-actions">
            <span class="muted">0 步</span>
            <button type="button" class="secondary small" data-open-pgn disabled>PGN</button>
          </div>
        </div>
        <div class="muted">尚未走子。</div>
      `;
      return;
    }
    const total = moves.length;
    const replay = this.replayIndex();
    const startParts = state.start_fen.split(" ");
    const startFullMove = Number(startParts[5]);
    let moveNumber =
      Number.isFinite(startFullMove) && startFullMove > 0 ? startFullMove : 1;
    const lastIndex = total - 1;

    interface Cell {
      ply: number;
      html: string;
      cls: string;
    }
    interface Row {
      number: number;
      white?: Cell;
      black?: Cell;
    }
    const cellFor = (index: number): Cell => {
      const move = moves[index];
      const annHtml =
        annotationsVisible && move.annotation?.symbol
          ? `<span class="ann-symbol" style="color:${annotationColor(
              move.annotation.category,
            )}">${escapeHtml(move.annotation.symbol)}</span>`
          : "";
      const isLiveLast = replay === null && index === lastIndex;
      const isReplaySelected = replay !== null && replay === index + 1;
      const cls = [
        "move-cell",
        isLiveLast ? "last-ply" : "",
        isReplaySelected ? "selected-ply" : "",
      ]
        .filter(Boolean)
        .join(" ");
      return {
        ply: index + 1,
        html: `${escapeHtml(move.san)}${annHtml}`,
        cls,
      };
    };

    const rows: Row[] = [];
    let current: Row | null = null;
    moves.forEach((move, index) => {
      const cell = cellFor(index);
      if (move.color === "white") {
        if (current && current.white === undefined) {
          current.white = cell;
        } else {
          current = { number: moveNumber, white: cell };
          rows.push(current);
          moveNumber += 1;
        }
      } else {
        if (!current || current.black !== undefined) {
          current = { number: moveNumber };
          rows.push(current);
        }
        current.black = cell;
        moveNumber += 1;
      }
    });
    const cellHtml = (cell: Cell | undefined): string => {
      if (!cell) return `<td></td>`;
      return `<td class="${cell.cls}" data-ply="${cell.ply}">${cell.html}</td>`;
    };
    const rowsHtml = rows
      .map(
        (row) => `
        <tr>
          <td class="move-num">${row.number}.</td>
          ${cellHtml(row.white)}
          ${cellHtml(row.black)}
        </tr>
      `,
      )
      .join("");

    const atStart = replay !== null && replay <= 0;
    const atEnd = replay === null || replay >= total;
    const currentPly = replay ?? total;
    const controls = `
      <div class="replay-controls">
        <button type="button" class="secondary small" data-replay="first" title="开局" ${
          atStart ? "disabled" : ""
        }>⏮</button>
        <button type="button" class="secondary small" data-replay="prev" title="上一步" ${
          atStart ? "disabled" : ""
        }>◀</button>
        <button type="button" class="secondary small" data-replay="next" title="下一步" ${
          atEnd ? "disabled" : ""
        }>▶</button>
        <button type="button" class="secondary small" data-replay="last" title="最后一步" ${
          atEnd ? "disabled" : ""
        }>⏭</button>
        <button type="button" class="secondary small" data-replay="current" title="回到当前对局" ${
          replay === null ? "disabled" : ""
        }>回到当前</button>
        <span class="muted small replay-label">${
          replay !== null ? `回放 ${currentPly}/${total}` : `共 ${total} 步`
        }</span>
      </div>
    `;
    const tip = state.external
      ? "Lichess 外部对弈：点击任意着法可回放该局面。"
      : state.mode === "career" && !state.game_over
        ? "生涯模式：可回放棋谱；对局结束后才能查看引擎分析与评注。"
        : "点击任意着法可回放该局面；回放时棋盘输入锁定。";
    this.movesPanelEl.innerHTML = `
      <div class="panel-head">
        <h2>棋谱</h2>
        <div class="panel-head-actions">
          <span class="muted">${total} 步</span>
          <button type="button" class="secondary small" data-open-pgn>PGN</button>
        </div>
      </div>
      ${controls}
      <div class="moves-scroll">
        <table class="moves-table">
          <thead><tr><th>#</th><th>白</th><th>黑</th></tr></thead>
          <tbody>${rowsHtml}</tbody>
        </table>
      </div>
      <div class="muted small moves-tip">${tip}</div>
    `;
  }

  private async copyPgn(): Promise<void> {
    const text = this.pgnTextEl.value || this.pgnText;
    try {
      await navigator.clipboard.writeText(text);
      this.toast("PGN 已复制", "info");
    } catch {
      this.pgnTextEl.select();
      const ok = document.execCommand("copy");
      this.toast(ok ? "PGN 已复制" : "复制失败，请手动选择文本", ok ? "info" : "error");
    }
  }

  private downloadPgn(): void {
    const text = this.pgnTextEl.value || this.pgnText;
    const blob = new Blob([text], { type: "application/x-chess-pgn;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `chess-${Date.now()}.pgn`;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    URL.revokeObjectURL(url);
  }

  private toast(message: string, kind: "info" | "error" | "warning" = "info"): void {
    if (this.destroyed) return;
    this.toastEl.textContent = message;
    this.toastEl.className = `toast ${kind}`;
    if (this.toastTimer !== null) {
      window.clearTimeout(this.toastTimer);
    }
    this.toastTimer = window.setTimeout(() => {
      this.toastEl.classList.add("hidden");
      this.toastTimer = null;
    }, 3600);
  }
}

export function timeControlLabel(tc: {
  key: string;
  category: string;
}): string {
  return `${tc.key} · ${TIME_CATEGORY_LABELS[tc.category] ?? tc.category}`;
}

import { sendAction } from "../api";
import { announceBoardMove, playBoardSound } from "../audio";
import {
  annotationLabel,
  escapeHtml,
  formatClock,
  formatCp,
  otherColor,
  reasonLabel,
  sideLabel,
  spokenMoveAnnouncement,
  timeCategoryLabel,
  type SideColor,
} from "../format";
import { t } from "../i18n";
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
  return spokenMoveAnnouncement({
    color: move.color,
    piece: move.piece,
    from: move.from,
    to: move.to,
    capture: move.capture,
    promotion: move.promotion,
    castle: move.castle,
    check: move.check,
  });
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
          t("game.reminder", {
            seconds: Math.floor(payload.seconds ?? 0),
            limit: payload.limit ?? 0,
          }),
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
            <span class="game-title-text">${t("catalog.chess")}</span>
            <span id="game-mode-badge" class="badge accent"></span>
          </div>
          <div class="game-topbar-actions">
            <button type="button" class="secondary small" data-action="switch-mode">${t("game.switchMode")}</button>
            <button type="button" class="secondary small" data-action="back-title">${t("common.backTitle")}</button>
            <button type="button" class="secondary small" id="sidebar-toggle">${t("game.sidebarCollapse")}</button>
          </div>
        </header>
        <main class="game-layout" id="game-layout">
          <section class="board-area">
            <div id="player-top" class="player-strip hidden"></div>
            <div class="board-with-eval">
              <div id="eval-bar" class="eval-bar" title="${t("game.evalTitleInitial")}">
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
              <span id="thinking-badge" class="thinking-badge hidden">${t("game.thinkingBadge")}</span>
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
              <h2>${t("game.pgnTitle")}</h2>
              <button id="pgn-close" class="secondary small" type="button">${t("common.close")}</button>
            </div>
            <textarea id="pgn-text" class="pgn-text" readonly rows="12"></textarea>
            <div class="button-row">
              <button id="pgn-copy" type="button">${t("game.copy")}</button>
              <button id="pgn-download" class="secondary" type="button">${t("game.downloadPgn")}</button>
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
    this.sidebarToggleEl.textContent = this.sidebarCollapsed
      ? t("game.sidebarExpand")
      : t("game.sidebarCollapse");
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
    if (ok) this.toast(t("toast.calibrationUpdated"), "info");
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
        newMoves
          .map((move) => moveAnnouncement(move))
          .join(t("game.moveJoin")),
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
          this.toast(t("toast.drawOffered"), "info");
        } else {
          this.toast(t("toast.drawDeclined"), "warning");
        }
      }
    } else if (tool === "resign") {
      const resignColor = this.resolveResignColor();
      if (!resignColor) return;
      if (!window.confirm(t("dialogs.confirmResign", { side: sideLabel(resignColor) })))
        return;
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
      if (ok) this.toast(t("toast.rematchStarted"), "info");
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
          ? t("game.mode.careerRanked")
          : t("game.mode.careerCasual")
        : t("game.mode.sandbox");
    const modeLabel = state.external
      ? t("game.mode.external", {
          mode: state.mode === "career" ? t("common.career") : t("common.freeMode"),
        })
      : baseModeLabel;
    this.modeBadgeEl.textContent = modeLabel;
    const timeLabel =
      state.time_mode === "realtime"
        ? `${state.clock.minutes}+${state.clock.increment}`
        : t("common.unlimited");
    let detail = "";
    if (state.external) {
      const white = state.players.white;
      const black = state.players.black;
      detail = `
        <div class="kv"><span>${t("format.sides.white")}</span><b>${escapeHtml(
          white?.name ?? t("format.sides.white"),
        )}${white?.rating ? `（${white.rating}）` : ""}</b></div>
        <div class="kv"><span>${t("format.sides.black")}</span><b>${escapeHtml(
          black?.name ?? t("format.sides.black"),
        )}${black?.rating ? `（${black.rating}）` : ""}</b></div>
        <div class="kv"><span>${t("game.info.yourColor")}</span><b>${sideLabel(state.player_color)}</b></div>
        <div class="kv"><span>${t("game.info.lichessGame")}</span><b>${escapeHtml(
          state.external_game_id ?? "—",
        )}</b></div>
        ${
          state.mode === "career"
            ? `<div class="kv"><span>${t("common.currentRating")}</span><b>${state.rating ?? state.career.rating}</b></div>`
            : ""
        }
      `;
    } else if (state.mode === "career") {
      const opponentColor = state.engine_color ?? otherColor(state.player_color);
      const opponentName = state.players[opponentColor]?.name ?? t("common.engine");
      detail = `
        <div class="kv"><span>${t("game.info.opponent")}</span><b>${escapeHtml(opponentName)}</b></div>
        <div class="kv"><span>${t("game.info.color")}</span><b>${sideLabel(state.player_color)}</b></div>
        <div class="kv"><span>${t("game.info.opponentStrength")}</span><b>${
          state.career_mode === "ranked"
            ? t("game.info.ratingFollows", { rating: state.opponent_rating ?? "—" })
            : t("game.info.referenceRating", { rating: state.opponent_rating ?? "—" })
        }</b></div>
        ${
          state.mode === "career"
            ? `<div class="kv"><span>${t("common.currentRating")}</span><b>${state.rating ?? state.career.rating}</b></div>`
            : ""
        }
      `;
    } else {
      detail = `
        <div class="kv"><span>${t("format.sides.white")}</span><b>${escapeHtml(
          state.players.white?.name ?? t("format.sides.white"),
        )}</b></div>
        <div class="kv"><span>${t("format.sides.black")}</span><b>${escapeHtml(
          state.players.black?.name ?? t("format.sides.black"),
        )}</b></div>
      `;
    }
    this.basicPanelEl.innerHTML = `
      <div class="panel-head"><h2>${t("game.info.title")}</h2><span class="badge accent">${modeLabel}</span></div>
      ${detail}
      <div class="kv"><span>${t("game.info.timeControl")}</span><b>${escapeHtml(timeLabel)}</b></div>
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
      <div class="panel-head"><h2>${t("game.actions.title")}</h2></div>
      <div class="action-grid">
        <button type="button" class="secondary" data-tool="undo" ${
          canUndo ? "" : "disabled"
        }>${t("game.actions.undo")}</button>
        <button type="button" class="secondary" data-tool="draw" ${
          canDraw ? "" : "disabled"
        }>${t("game.actions.draw")}</button>
        <button type="button" class="danger" data-tool="resign" ${
          canResign ? "" : "disabled"
        }>${t("game.actions.resign")}</button>
        ${sandbox ? `<button type="button" class="secondary" data-tool="hint" ${
          canHint ? "" : "disabled"
        }>${t("game.actions.hint")}</button>` : ""}
        ${sandbox ? `<button type="button" class="secondary" data-tool="pause" ${
          canPause ? "" : "disabled"
        }>${state.paused ? t("game.actions.resume") : t("game.actions.pause")}</button>` : ""}
        <button type="button" class="secondary" data-tool="flip">${t("game.actions.flip")}</button>
        ${
          canRematch
            ? `<button type="button" class="primary action-wide" data-tool="rematch">${
                external ? t("game.actions.backToSetup") : t("game.actions.rematch")
              }</button>`
            : ""
        }
      </div>
      ${
        external
          ? `<div class="muted small panel-note">${t("game.actions.externalNote")}</div>`
          : state.mode === "career" && !state.game_over
            ? `<div class="muted small panel-note">${t("game.actions.careerNote")}</div>`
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
      return `<div class="muted small">${t("game.analysis.careerLocked")}</div>`;
    }
    if (!this.showAnnotations) {
      return `<div class="muted small">${t("game.analysis.annotationsHidden")}</div>`;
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
      return `<div class="muted small">${escapeHtml(
        t("game.analysis.waitingEval", { san: move.san }),
      )}</div>`;
    }
    if (!ann.symbol) {
      return `<div class="annotation-current normal">${escapeHtml(
        t("game.analysis.normalMove", { san: move.san }),
      )}</div>`;
    }
    const label = annotationLabel(ann.category);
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
          `<span class="legend-item" title="${annotationLabel(category)}"><i class="legend-dot" style="background:${annotationColor(
            category,
          )}"></i>${symbol} ${annotationLabel(category)}</span>`,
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
      analysisHtml = `<div class="muted small">${t("game.analysis.replayMode", {
        ply: replay,
        total: state.moves.length,
      })}</div>`;
    } else if (!this.options.analysis?.enabled) {
      analysisHtml = `<div class="muted small">${t("game.analysis.noStockfish")}</div>`;
    } else if (state.analysis?.error) {
      analysisHtml = `<div class="muted small">${t("game.analysis.unavailable", {
        error: escapeHtml(state.analysis.error),
      })}</div>`;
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
          ? t("game.analysis.depth", { depth: state.analysis.depth })
          : "";
      const pv = (state.analysis.pv_san ?? []).slice(0, 8).join(" ");
      const nodes =
        state.analysis.nodes !== null && state.analysis.nodes !== undefined
          ? t("game.analysis.nodes", {
              nodes: state.analysis.nodes.toLocaleString(),
            })
          : "";
      analysisHtml = `
        <div class="analysis-score-row">
          <span class="eval-score">${escapeHtml(evalText)}</span>
          <span class="muted small">${escapeHtml(depth)}${escapeHtml(nodes)}</span>
        </div>
        ${
          state.analysis.terminal
            ? `<div class="muted small">${t("game.analysis.terminal")}</div>`
            : pv
              ? `<div class="pv-line">${escapeHtml(pv)}</div>`
              : `<div class="muted small">${t("game.analysis.noPv")}</div>`
        }
      `;
    } else {
      analysisHtml =
        state.mode === "career"
          ? `<div class="muted small">${t("game.analysis.computingPostGame")}</div>`
          : `<div class="muted small">${t("game.analysis.computing")}</div>`;
    }
    this.evalBarEl.classList.toggle("flipped", state.flipped);
    this.evalWhiteEl.style.height = `${evalPct}%`;
    this.evalBarEl.title = t("game.analysis.evalTitle", { eval: evalText });
    const title =
      state.mode === "career"
        ? t("game.analysis.careerTitle")
        : t("game.analysis.title");
    const careerNote =
      state.mode === "career"
        ? `<div class="info-box compact">${t("game.analysis.careerEndedNote")}</div>`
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
      } /> ${t("game.analysis.showAnnotations")}</label>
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
        <div class="panel-head"><h2>${t("game.calibration.title")}</h2></div>
        <div class="muted small">${t("game.calibration.bothHumans")}</div>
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
              <span class="badge">${isUci ? t("common.uci") : t("common.builtin")}</span>
            </div>
            ${
              isUci
                ? `<div class="field compact">
                     <label>${t("setup.targetElo")}</label>
                     <input type="number" min="400" max="3500" step="10" value="${escapeHtml(
                       targetElo,
                     )}" placeholder="${t("setup.targetEloPlaceholder")}" data-cal-color="${color}" data-cal-field="target_elo" />
                   </div>`
                : ""
            }
            <div class="field compact">
              <label>${t("setup.timeLimit")}</label>
              <input type="number" min="0.05" max="30" step="0.05" value="${timeLimit}" data-cal-color="${color}" data-cal-field="time_limit" />
            </div>
            <div class="field compact">
              <label>${t("setup.searchDepth")}</label>
              <input type="number" min="0" max="30" step="1" value="${depth}" data-cal-color="${color}" data-cal-field="depth" />
            </div>
            ${
              isUci
                ? `<div class="field compact">
                     <label>Skill Level <span data-cal-skill-label="${color}">${skill}</span></label>
                     <input type="range" min="0" max="20" step="1" value="${skill}" data-cal-color="${color}" data-cal-field="skill_level" />
                   </div>`
                : `<div class="muted small">${t("game.calibration.builtinNote")}</div>`
            }
            <button type="button" class="small" data-calibrate-apply="${color}">${t("game.calibration.apply")}</button>
          </div>
        `;
      })
      .join("");
    this.calibrationPanelEl.innerHTML = `
      <div class="panel-head"><h2>${t("game.calibration.title")}</h2><span class="muted small">${t("game.calibration.sandboxOnly")}</span></div>
      ${sections}
      <div class="muted small panel-note">${t("game.calibration.settingsNote")}</div>
    `;
  }

  private updateThinkingDisplay(): void {
    const state = this.session.state;
    if (state.engine_thinking && !state.game_over) {
      this.thinkingEl.classList.remove("hidden");
      const side = state.players[state.turn]?.name ?? sideLabel(state.turn);
      this.thinkingEl.textContent = t("game.status.thinkingSide", { side });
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
    const name =
      info?.name || (info?.kind === "human" ? t("common.player") : sideLabel(color));
    const kindLabel =
      info?.kind === "human" ? t("common.human") : t("common.engine");
    const ratingText = state.external
      ? info?.rating
        ? t("game.player.rating", { rating: info.rating })
        : ""
      : state.mode === "career" && color === state.engine_color
        ? t("game.player.referenceRating", {
            rating: state.opponent_rating ?? info?.rating ?? "—",
          })
        : state.mode === "career"
          ? t("game.player.rating", {
              rating: info?.rating ?? state.rating ?? "—",
            })
          : info?.kind === "human"
            ? ""
            : t("game.player.referenceRating", { rating: info?.rating ?? "—" });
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
          } title="${
            pendingHere ? t("game.player.confirmTitleReady") : t("game.player.confirmTitleIdle")
          }">${t("game.player.confirm")}</button>
          <button type="button" class="small secondary" data-clock-action="cancel-move" data-clock-btn-color="${color}" ${
            pendingHere ? "" : "disabled"
          } title="${
            pendingHere ? t("game.player.cancelTitleReady") : t("game.player.cancelTitleIdle")
          }">${t("game.player.cancel")}</button>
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
      this.statusEl.textContent = t("game.status.replay", {
        ply: replay,
        total: state.moves.length,
      });
      return;
    }
    if (state.game_over) {
      this.statusEl.textContent = this.resultHeadline(state);
      return;
    }
    if (state.paused) {
      this.statusEl.textContent = t("game.status.paused");
      return;
    }
    if (state.pending_move) {
      const pending = state.pending_move;
      const side = sideLabel(pending.color);
      if (state.external) {
        this.statusEl.textContent = t("game.status.pendingExternal", { side });
        return;
      }
      this.statusEl.textContent = state.clock.enabled
        ? t("game.status.pendingTimed", { side })
        : t("game.status.pending", { side });
      return;
    }
    if (state.engine_thinking) {
      const name = state.players[state.turn]?.name ?? t("common.engine");
      this.statusEl.textContent = t("game.status.thinkingWithName", {
        side: sideLabel(state.turn),
        name,
      });
      return;
    }
    let who: string;
    if (state.external) {
      who =
        state.turn === state.player_color
          ? t("game.status.yourTurnExternal", { side: sideLabel(state.turn) })
          : t("game.status.waitingExternal", { side: sideLabel(state.turn) });
    } else {
      const sideInfo = state.players[state.turn];
      who =
        sideInfo?.kind === "human"
          ? t("game.status.yourTurn", { side: sideLabel(state.turn) })
          : t("game.status.engineTurn", { side: sideLabel(state.turn) });
    }
    let text = state.in_check ? t("game.status.withCheck", { who }) : who;
    if (state.hint && state.hint_allowed) {
      text += t("game.status.hintSuffix", { san: state.hint.san });
    }
    this.statusEl.textContent = text;
  }

  private resultHeadline(state: ChessSnapshot): string {
    const outcome = state.outcome;
    if (!outcome) return state.result_text || t("game.result.ended");
    const reason = reasonLabel(outcome.reason);
    if (outcome.draw || !outcome.winner) {
      return t("game.result.draw", { reason });
    }
    const winnerInfo = state.players[outcome.winner];
    const winnerName = winnerInfo?.name ?? sideLabel(outcome.winner);
    return t("game.result.win", {
      side: sideLabel(outcome.winner),
      name: winnerName,
      reason,
    });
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
      const gameRef = state.external_game_id
        ? t("game.result.gameRef", { id: state.external_game_id })
        : "";
      if (state.mode === "career" && last) {
        const outcomeLabel =
          last.result === "win"
            ? t("common.win")
            : last.result === "loss"
              ? t("common.loss")
              : t("common.draw");
        if (state.career_mode === "ranked") {
          const delta = last.rating_delta;
          const sign = delta > 0 ? "+" : "";
          detail = t("game.result.externalRanked", {
            gameRef,
            outcome: outcomeLabel,
            before: last.rating_before ?? "—",
            after: last.rating_after ?? state.rating ?? "—",
            delta: `${sign}${delta}`,
          });
        } else {
          detail = t("game.result.externalCasual", {
            gameRef,
            outcome: outcomeLabel,
          });
        }
      } else {
        detail = t("game.result.externalSandbox", { gameRef });
      }
    } else if (state.mode === "career" && last) {
      const outcomeLabel =
        last.result === "win"
          ? t("common.win")
          : last.result === "loss"
            ? t("common.loss")
            : t("common.draw");
      if (state.career_mode === "ranked") {
        const delta = last.rating_delta;
        const sign = delta > 0 ? "+" : "";
        detail = t("game.result.ranked", {
          outcome: outcomeLabel,
          before: last.rating_before ?? "—",
          after: last.rating_after ?? state.rating ?? "—",
          delta: `${sign}${delta}`,
        });
      } else {
        detail = t("game.result.casual", { outcome: outcomeLabel });
      }
    } else {
      detail = t("game.result.sandbox");
    }
    const stats = last?.stats;
    let summary = "";
    if (stats) {
      const avg =
        stats.avg_cp_loss !== null && stats.avg_cp_loss !== undefined
          ? t("game.result.summaryAvg", {
              value: Number(stats.avg_cp_loss).toFixed(1),
            })
          : "";
      summary = `<div class="result-detail">${t("game.result.summary", {
        moves: stats.moves ?? 0,
        captures: stats.captures ?? 0,
        lost: stats.lost_pieces ?? 0,
        undos: stats.undos ?? 0,
        avg,
      })}</div>`;
    }
    this.resultEl.classList.remove("hidden");
    this.resultEl.innerHTML = `
      <div class="result-title">${escapeHtml(headline)}</div>
      <div class="result-detail">${escapeHtml(detail)}</div>
      ${summary}
      <div class="muted small">${
        state.external
          ? state.mode === "career"
            ? t("game.result.noteExternalCareer")
            : t("game.result.noteExternalSandbox")
          : state.mode === "career"
            ? t("game.result.noteCareer")
            : t("game.result.noteSandbox")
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
          <h2>${t("game.moves.title")}</h2>
          <div class="panel-head-actions">
            <span class="muted">${t("game.moves.count", { total: 0 })}</span>
            <button type="button" class="secondary small" data-open-pgn disabled>PGN</button>
          </div>
        </div>
        <div class="muted">${t("game.moves.empty")}</div>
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
        <button type="button" class="secondary small" data-replay="first" title="${t("game.moves.first")}" ${
          atStart ? "disabled" : ""
        }>⏮</button>
        <button type="button" class="secondary small" data-replay="prev" title="${t("game.moves.prev")}" ${
          atStart ? "disabled" : ""
        }>◀</button>
        <button type="button" class="secondary small" data-replay="next" title="${t("game.moves.next")}" ${
          atEnd ? "disabled" : ""
        }>▶</button>
        <button type="button" class="secondary small" data-replay="last" title="${t("game.moves.last")}" ${
          atEnd ? "disabled" : ""
        }>⏭</button>
        <button type="button" class="secondary small" data-replay="current" title="${t("game.moves.currentTitle")}" ${
          replay === null ? "disabled" : ""
        }>${t("game.moves.current")}</button>
        <span class="muted small replay-label">${
          replay !== null
            ? t("game.moves.replayLabel", { current: currentPly, total })
            : t("game.moves.totalLabel", { total })
        }</span>
      </div>
    `;
    const tip = state.external
      ? t("game.moves.tipExternal")
      : state.mode === "career" && !state.game_over
        ? t("game.moves.tipCareer")
        : t("game.moves.tip");
    this.movesPanelEl.innerHTML = `
      <div class="panel-head">
        <h2>${t("game.moves.title")}</h2>
        <div class="panel-head-actions">
          <span class="muted">${t("game.moves.count", { total })}</span>
          <button type="button" class="secondary small" data-open-pgn>PGN</button>
        </div>
      </div>
      ${controls}
      <div class="moves-scroll">
        <table class="moves-table">
          <thead><tr><th>#</th><th>${t("common.whiteShort")}</th><th>${t("common.blackShort")}</th></tr></thead>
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
      this.toast(t("toast.pgnCopied"), "info");
    } catch {
      this.pgnTextEl.select();
      const ok = document.execCommand("copy");
      this.toast(
        ok ? t("toast.pgnCopied") : t("toast.pgnCopyFailed"),
        ok ? "info" : "error",
      );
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
  return `${tc.key} · ${timeCategoryLabel(tc.category)}`;
}

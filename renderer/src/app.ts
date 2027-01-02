import {
  checkUpdate,
  chessProfile,
  createChessSession,
  deleteSession,
  exitApp,
  getCatalog,
  getChessOptions,
  getHealth,
  getSession,
  getSettings,
  getUpdateStatus,
  installUpdate,
  lichessProfile,
  saveSettings,
} from "./api";
import { ChessGameView } from "./chess/gameView";
import { announceBoardMove, playBoardSound } from "./audio";
import {
  kingsFromPieces,
  piecesFromFen,
  renderBoard,
  type BoardView,
} from "./chess/board";
import {
  ANNOTATION_LABELS,
  escapeHtml,
  formatAverageCp,
  formatCp,
  formatSeconds,
  otherColor,
  PIECE_NAMES,
  reasonLabel,
  sideLabel,
  spokenMoveAnnouncement,
  TIME_CATEGORY_LABELS,
  type SideColor,
} from "./format";
import type {
  ActiveCareer,
  CareerRecord,
  CatalogGame,
  ChessOptions,
  EngineRecord,
  EngineStrength,
  HistoryEntry,
  LichessAccount,
  LichessGame,
  LichessPuzzle,
  LichessPuzzleHint,
  ProfileResponse,
  PuzzleStats,
  SessionView,
  SseMessage,
} from "./types";

type Screen =
  | "title"
  | "select"
  | "settings"
  | "general-settings"
  | "setup"
  | "game"
  | "lichess-puzzles";
type UiMode = "career" | "sandbox";
type CareerMode = "ranked" | "casual";

interface SandboxSideSetup {
  sideId: string;
  targetElo: string;
  skill: number;
  depth: number;
  timeLimit: number;
}

interface SandboxSetup {
  white: SandboxSideSetup;
  black: SandboxSideSetup;
  startFen: string;
}

interface SetupState {
  careerMode: CareerMode;
  color: SideColor;
  opponentId: string;
  casualRating: number;
  timeKey: string;
  customMinutes: number;
  customIncrement: number;
  external: boolean;
  sandbox: SandboxSetup;
}

const PIECE_ORDER = ["P", "N", "B", "R", "Q", "K"];
const CAPTURE_ORDER = ["P", "N", "B", "R", "Q"];
const PROMO_ORDER = ["Q", "R", "B", "N"];
const UI_SCALE_KEY = "mss.uiScale";
const UI_SCALE_OPTIONS = [80, 90, 100, 110, 120, 130, 150];
const DEFAULT_UI_SCALE = 110;
const MOVE_ANIMATION_KEY = "mss.moveAnimationMs";
const DEFAULT_MOVE_ANIMATION_MS = 400;
const MOVE_ANIMATION_OPTIONS = [
  { value: 0, label: "关闭", short: "关闭" },
  { value: 200, label: "快（200 毫秒）", short: "200 毫秒" },
  { value: 400, label: "标准（400 毫秒）", short: "400 毫秒" },
  { value: 650, label: "慢（650 毫秒）", short: "650 毫秒" },
  { value: 900, label: "很慢（900 毫秒）", short: "900 毫秒" },
];

const PUZZLE_DIFFICULTY_PRESETS: CSelectOption[] = [
  { value: "easiest", label: "最容易", short: "最容易" },
  { value: "easier", label: "较容易", short: "较容易" },
  { value: "normal", label: "普通", short: "普通" },
  { value: "harder", label: "较难", short: "较难" },
  { value: "hardest", label: "最难", short: "最难" },
];

function formatAverageRating(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  const rounded = Math.round(number);
  return Math.abs(number - rounded) < 0.05 ? String(rounded) : number.toFixed(1);
}

function defaultReminderForTime(minutes: number, increment: number): number {
  if (minutes <= 0) return 0;
  const estimate = minutes + increment * (2 / 3);
  if (estimate < 3) return 5;
  if (estimate < 8) return 10;
  if (estimate < 25) return 30;
  return 60;
}

const LICHESS_LEVEL_ESTIMATES: Record<number, number> = {
  1: 960,
  2: 1140,
  3: 1360,
  4: 1590,
  5: 1800,
  6: 2040,
  7: 2360,
  8: 2780,
};

function lichessLevelForRating(rating: number): number {
  const value = Math.max(400, Math.min(3500, Number(rating) || 1500));
  let best = 1;
  let bestGap = Number.POSITIVE_INFINITY;
  for (let level = 1; level <= 8; level += 1) {
    const gap = Math.abs((LICHESS_LEVEL_ESTIMATES[level] ?? 1500) - value);
    if (gap < bestGap) {
      bestGap = gap;
      best = level;
    }
  }
  return best;
}

function moveAnimationShort(ms: number): string {
  return MOVE_ANIMATION_OPTIONS.find((option) => option.value === ms)?.short ?? `${ms} 毫秒`;
}

function loadMoveAnimationMs(): number {
  try {
    const raw = Number(window.localStorage.getItem(MOVE_ANIMATION_KEY));
    if (Number.isFinite(raw) && raw >= 0 && raw <= 3000) return Math.round(raw);
  } catch {
    // ignore storage errors
  }
  return DEFAULT_MOVE_ANIMATION_MS;
}

function loadUiScale(): number {
  try {
    const raw = Number(window.localStorage.getItem(UI_SCALE_KEY));
    if (Number.isFinite(raw) && raw >= 70 && raw <= 200) return raw;
  } catch {
    // ignore storage errors
  }
  return DEFAULT_UI_SCALE;
}

function applyUiScale(scale: number): void {
  const safe = Math.max(70, Math.min(200, Math.round(scale)));
  const factor = safe / 100;
  document.documentElement.style.setProperty("zoom", String(factor));
  document.documentElement.style.setProperty("--ui-scale", String(factor));
  try {
    window.localStorage.setItem(UI_SCALE_KEY, String(safe));
  } catch {
    // ignore storage errors
  }
}

interface CSelectOption {
  value: string;
  label: string;
  short?: string;
  disabled?: boolean;
}

function cselectHtml(id: string, value: string, options: CSelectOption[]): string {
  const selected = options.find((option) => option.value === value) ?? options[0];
  const triggerText = selected ? selected.short ?? selected.label : "";
  const menu = options
    .map((option) => {
      const isSelected = option.value === value;
      return `<div class="cselect-option ${isSelected ? "selected" : ""} ${
        option.disabled ? "disabled" : ""
      }" role="option" aria-selected="${isSelected}" data-app-action="cselect-pick" data-cselect-id="${escapeHtml(
        id,
      )}" data-value="${escapeHtml(option.value)}" data-short="${escapeHtml(
        option.short ?? option.label,
      )}">${escapeHtml(option.label)}</div>`;
    })
    .join("");
  return `
    <div class="cselect" data-cselect-id="${escapeHtml(id)}">
      <div class="cselect-trigger" role="combobox" tabindex="0" data-app-action="cselect-toggle" data-cselect-id="${escapeHtml(
        id,
      )}">
        <span class="cselect-value">${escapeHtml(triggerText)}</span>
        <span class="cselect-arrow" aria-hidden="true">▾</span>
      </div>
      <div class="cselect-menu" role="listbox">${menu}</div>
    </div>
  `;
}

function defaultSandboxSide(sideId: string, record?: EngineRecord): SandboxSideSetup {
  if (sideId === "human" || !record) {
    return { sideId: "human", targetElo: "", skill: 20, depth: 0, timeLimit: 0.8 };
  }
  const strength = record.strength;
  return {
    sideId,
    targetElo: strength.target_elo === null ? "" : String(strength.target_elo),
    skill: strength.skill_level,
    depth: strength.depth,
    timeLimit: strength.time_limit,
  };
}

function breakdownText(map: Record<string, number> | undefined, order: string[]): string {
  if (!map) return "—";
  const parts = order
    .map((key) => `${PIECE_NAMES[key] ?? key} ${Number(map[key] ?? 0)}`)
    .filter((part) => !part.endsWith(" 0"));
  return parts.length > 0 ? parts.join(" · ") : "无";
}

function reasonBreakdown(map: Record<string, number> | undefined): string {
  if (!map) return "—";
  const entries = Object.entries(map).filter(([, count]) => Number(count) > 0);
  if (entries.length === 0) return "—";
  return entries
    .map(([reason, count]) => `${reasonLabel(reason)} ${count}`)
    .join(" · ");
}

function annotationBreakdown(map: Record<string, number> | undefined): string {
  const order = ["brilliant", "good", "normal", "inaccuracy", "mistake", "blunder"];
  if (!map) return "—";
  return order
    .map((key) => `${ANNOTATION_LABELS[key] ?? key} ${Number(map[key] ?? 0)}`)
    .join(" · ");
}

export class App {
  private readonly root: HTMLElement;
  private screenRoot!: HTMLElement;
  private appToastEl!: HTMLElement;
  private screen: Screen = "title";
  private setupMode: UiMode = "career";
  private lastMode: UiMode = "career";
  private options: ChessOptions | null = null;
  private catalog: CatalogGame[] = [];
  private gameView: ChessGameView | null = null;
  private eventSource: EventSource | null = null;
  private toastTimer: number | null = null;
  private measureBusy: string | null = null;
  private installBusy = false;
  private starting = false;
  private casualTouched = false;
  private uiScale = DEFAULT_UI_SCALE;
  private moveAnimationMs = DEFAULT_MOVE_ANIMATION_MS;
  private autoCheckUpdate = false;
  private updateBusy = false;
  private updateMessage = "";
  private updateAvailableVersion: string | null = null;
  private updateRestartRequired = false;
  private autoConfirmMove = false;
  private boardSoundEnabled = true;
  private moveAnnounceEnabled = true;
  private lichessToken = "";
  private lichessValid = false;
  private lichessAccount: LichessAccount | null = null;
  private lichessError = "";
  private lichessTokenBusy = false;
  private lichessGamesBusy = false;
  private lichessGames: LichessGame[] = [];
  private lichessSelectedGameId: string | null = null;
  private lichessPuzzleBusy = false;
  private lichessPuzzle: LichessPuzzle | null = null;
  private lichessPuzzleSelected: string | null = null;
  private lichessPuzzleHint: LichessPuzzleHint | null = null;
  private lichessPuzzleHintBusy = false;
  private lichessPuzzleDifficulty = "recommended";
  private lichessPuzzleCustomRating = 1500;
  private lichessPuzzleCustomTouched = false;
  private puzzleStats: PuzzleStats | null = null;
  private puzzleStatsLoading = false;
  private puzzleStatsResetArmed = false;
  private puzzleStatsResetTimer: number | null = null;
  private lichessAiLevel = 2;
  private lichessAiColor = "random";
  private lichessCasualOpponent: "ai" | "human" = "ai";
  private lichessChallengeUsername = "";
  private lichessChallengeBusy = false;
  private lichessPendingChallenge: {
    id: string;
    url: string;
    username: string;
  } | null = null;
  private lichessPendingTimer: number | null = null;
  private lichessPendingStartedAt = 0;

  private setup: SetupState = {
    careerMode: "ranked",
    color: "white",
    opponentId: "stockfish19",
    casualRating: 1500,
    timeKey: "none",
    customMinutes: 10,
    customIncrement: 0,
    external: false,
    sandbox: {
      white: defaultSandboxSide("human"),
      black: { sideId: "stockfish19", targetElo: "", skill: 20, depth: 0, timeLimit: 0.8 },
      startFen: "",
    },
  };

  constructor(root: HTMLElement) {
    this.root = root;
  }

  async mount(): Promise<void> {
    this.uiScale = loadUiScale();
    applyUiScale(this.uiScale);
    this.moveAnimationMs = loadMoveAnimationMs();
    this.root.innerHTML = `
      <div id="screen-root"></div>
      <div id="app-toast" class="toast hidden" role="status"></div>
    `;
    this.screenRoot = this.root.querySelector<HTMLElement>("#screen-root")!;
    this.appToastEl = this.root.querySelector<HTMLElement>("#app-toast")!;
    this.root.addEventListener("click", (event) => {
      const target = event.target as HTMLElement | null;
      if (!target) return;
      if (!target.closest(".cselect")) this.closeCselectMenus();
      const actionEl = target.closest<HTMLElement>("[data-app-action]");
      if (!actionEl) {
        const squareEl = target.closest<HTMLElement>(".square[data-square]");
        if (squareEl) this.handleBoardSquareClick(squareEl.dataset.square ?? "");
        return;
      }
      const action = actionEl.dataset.appAction ?? "";
      void this.handleAppAction(action, actionEl);
    });
    this.root.addEventListener("change", (event) => {
      const target = event.target as HTMLInputElement | null;
      if (!target) return;
      if (target.id === "settings-show-annotations") {
        try {
          window.localStorage.setItem(
            "mss.showAnnotations",
            target.checked ? "1" : "0",
          );
        } catch {
          // ignore storage errors
        }
        return;
      }
      if (target.id === "settings-auto-update") {
        this.autoCheckUpdate = target.checked;
        void saveSettings({ auto_check_update: this.autoCheckUpdate }).catch(
          () => undefined,
        );
        return;
      }
      if (target.id === "settings-auto-confirm") {
        this.autoConfirmMove = target.checked;
        void saveSettings({ auto_confirm_move: this.autoConfirmMove }).catch(
          () => undefined,
        );
        this.gameView?.setAutoConfirmMove(this.autoConfirmMove);
        return;
      }
      if (target.id === "settings-board-sound") {
        this.boardSoundEnabled = target.checked;
        void saveSettings({ board_sound_enabled: this.boardSoundEnabled }).catch(
          () => undefined,
        );
        this.gameView?.setAudioOptions(this.boardSoundEnabled, this.moveAnnounceEnabled);
        if (this.boardSoundEnabled) playBoardSound("move", true);
        return;
      }
      if (target.id === "settings-move-announce") {
        this.moveAnnounceEnabled = target.checked;
        void saveSettings({ move_announce_enabled: this.moveAnnounceEnabled }).catch(
          () => undefined,
        );
        this.gameView?.setAudioOptions(this.boardSoundEnabled, this.moveAnnounceEnabled);
        if (this.moveAnnounceEnabled) announceBoardMove("着法播报已开启", true);
        return;
      }
      if (this.screen === "setup") this.handleSetupChange(target);
    });
    this.root.addEventListener("input", (event) => {
      const target = event.target as HTMLInputElement | null;
      if (!target) return;
      if (target.id === "puzzle-custom-rating") {
        const parsed = Number(target.value);
        if (Number.isFinite(parsed) && parsed > 0) {
          this.lichessPuzzleCustomTouched = true;
          this.lichessPuzzleCustomRating = Math.max(
            400,
            Math.min(3500, Math.round(parsed)),
          );
        }
        return;
      }
      if (this.screen === "setup") this.handleSetupInput(target);
    });

    this.renderTitle();
    await this.boot();
  }

  private async boot(): Promise<void> {
    try {
      const [, catalog, settings] = await Promise.all([
        getHealth(),
        getCatalog(),
        getSettings().catch(() => ({} as Record<string, unknown>)),
      ]);
      this.catalog = catalog.games;
      const savedScale = Number(settings.ui_scale);
      if (Number.isFinite(savedScale) && savedScale >= 70 && savedScale <= 200) {
        this.uiScale = Math.round(savedScale);
        applyUiScale(this.uiScale);
      }
      const savedAnimation = Number(settings.animation_ms);
      if (
        settings.animation_ms !== undefined &&
        Number.isFinite(savedAnimation) &&
        savedAnimation >= 0 &&
        savedAnimation <= 3000
      ) {
        this.moveAnimationMs = Math.round(savedAnimation);
        try {
          window.localStorage.setItem(MOVE_ANIMATION_KEY, String(this.moveAnimationMs));
        } catch {
          // ignore storage errors
        }
      }
      this.autoCheckUpdate = settings.auto_check_update === true;
      this.autoConfirmMove = settings.auto_confirm_move === true;
      this.boardSoundEnabled = settings.board_sound_enabled !== false;
      this.moveAnnounceEnabled = settings.move_announce_enabled !== false;
      this.lichessToken =
        typeof settings.lichess_api_token === "string"
          ? settings.lichess_api_token.trim()
          : "";
      if (this.autoCheckUpdate) {
        window.setTimeout(() => {
          void this.refreshUpdateStatus();
        }, 2500);
      }
      await this.refreshOptions(true);
      this.connectEvents();
      if (this.screen === "title") this.renderTitle();
    } catch (error) {
      this.toast(`无法连接后端：${(error as Error).message}`, "error");
    }
  }

  private setUiScale(scale: number): void {
    this.uiScale = Math.max(70, Math.min(200, Math.round(scale)));
    applyUiScale(this.uiScale);
    void saveSettings({ ui_scale: this.uiScale }).catch(() => undefined);
    const current = this.root.querySelector<HTMLElement>("#ui-scale-current");
    if (current) current.textContent = `${this.uiScale}%`;
  }

  private async refreshUpdateStatus(): Promise<void> {
    try {
      const status = await getUpdateStatus();
      const updateStatus = status.update_status as
        | { update_available?: boolean; latest_version?: string; state?: string }
        | undefined;
      if (updateStatus?.update_available && updateStatus.latest_version) {
        this.updateAvailableVersion = updateStatus.latest_version;
        if (!this.updateMessage) {
          this.updateMessage = `发现新版本 ${updateStatus.latest_version}，可在“通用设置”中查看并更新。`;
        }
        this.toast(this.updateMessage, "info");
      }
    } catch {
      // auto status refresh is best-effort
    }
  }

  private async checkForUpdates(): Promise<void> {
    if (this.updateBusy) return;
    this.updateBusy = true;
    this.updateMessage = "正在检查更新…";
    if (this.screen === "general-settings") this.renderGeneralSettings();
    try {
      const result = await checkUpdate(true);
      if (result.error) {
        this.updateMessage = `检查更新失败：${result.error}`;
        this.updateAvailableVersion = null;
      } else if (result.update_available) {
        this.updateAvailableVersion = result.latest_version;
        this.updateMessage = `发现新版本 ${result.latest_version}（当前 ${result.current_version}）`;
      } else {
        this.updateAvailableVersion = null;
        this.updateMessage = `当前已是最新版本（${result.current_version}）`;
      }
    } catch (error) {
      this.updateMessage = `检查更新失败：${(error as Error).message}`;
      this.updateAvailableVersion = null;
    } finally {
      this.updateBusy = false;
      if (this.screen === "general-settings") this.renderGeneralSettings();
    }
  }

  private async installAvailableUpdate(): Promise<void> {
    if (this.updateBusy) return;
    const target = this.updateAvailableVersion;
    if (!target) return;
    if (
      !window.confirm(
        `确定下载并安装版本 ${target} 吗？安装期间将暂停写入用户数据，完成后需要重启应用。`,
      )
    ) {
      return;
    }
    this.updateBusy = true;
    this.updateMessage = "正在下载并安装更新…";
    if (this.screen === "general-settings") this.renderGeneralSettings();
    try {
      let result = await installUpdate(target, false);
      if (result.requires_confirmation) {
        if (
          !window.confirm(
            "固件分区已被修改，继续更新会覆盖这些修改。确定继续吗？",
          )
        ) {
          this.updateMessage = "已取消更新（分区修改未覆盖）。";
          return;
        }
        result = await installUpdate(target, true);
      }
      if (!result.ok) {
        this.updateMessage = `更新失败：${result.error ?? "未知错误"}`;
        return;
      }
      this.updateRestartRequired = true;
      this.updateMessage = "更新已安装，需要重启应用后生效。";
      if (
        window.confirm(
          "更新已安装，需要重启应用才能生效。现在退出应用吗？（稍后退出也可以，但请勿继续修改数据）",
        )
      ) {
        await this.exitApplication();
        return;
      }
    } catch (error) {
      this.updateMessage = `更新失败：${(error as Error).message}`;
    } finally {
      this.updateBusy = false;
      if (this.screen === "general-settings") this.renderGeneralSettings();
    }
  }

  private setMoveAnimationMs(ms: number): void {
    this.moveAnimationMs = Math.max(0, Math.min(3000, Math.round(ms)));
    try {
      window.localStorage.setItem(MOVE_ANIMATION_KEY, String(this.moveAnimationMs));
    } catch {
      // ignore storage errors
    }
    void saveSettings({ animation_ms: this.moveAnimationMs }).catch(() => undefined);
    const current = this.root.querySelector<HTMLElement>("#move-animation-current");
    if (current) current.textContent = moveAnimationShort(this.moveAnimationMs);
    this.gameView?.setAnimationDuration(this.moveAnimationMs);
  }

  private closeCselectMenus(exceptId?: string): void {
    this.root.querySelectorAll<HTMLElement>(".cselect.open").forEach((el) => {
      if (exceptId && el.dataset.cselectId === exceptId) return;
      el.classList.remove("open");
    });
  }

  private toggleCselect(id: string): void {
    const el = this.root.querySelector<HTMLElement>(
      `.cselect[data-cselect-id="${CSS.escape(id)}"]`,
    );
    if (!el) return;
    const willOpen = !el.classList.contains("open");
    this.closeCselectMenus();
    if (!willOpen) return;
    el.classList.add("open");
    const trigger = el.querySelector<HTMLElement>(".cselect-trigger");
    const menu = el.querySelector<HTMLElement>(".cselect-menu");
    if (trigger && menu) {
      const rect = trigger.getBoundingClientRect();
      const menuHeight = Math.min(menu.scrollHeight + 12, 260);
      const dropUp =
        rect.bottom + menuHeight > window.innerHeight && rect.top > menuHeight;
      el.classList.toggle("drop-up", dropUp);
    }
  }

  private pickCselect(id: string, value: string, short: string): void {
    this.closeCselectMenus();
    const el = this.root.querySelector<HTMLElement>(
      `.cselect[data-cselect-id="${CSS.escape(id)}"]`,
    );
    if (el) {
      const valueEl = el.querySelector<HTMLElement>(".cselect-value");
      if (valueEl) valueEl.textContent = short;
      el.querySelectorAll<HTMLElement>(".cselect-option").forEach((option) => {
        const selected = option.dataset.value === value;
        option.classList.toggle("selected", selected);
        option.setAttribute("aria-selected", selected ? "true" : "false");
      });
    }
    this.handleCselectPick(id, value);
  }

  private handleCselectPick(id: string, value: string): void {
    if (id === "general-ui-scale") {
      this.setUiScale(Number(value) || DEFAULT_UI_SCALE);
    } else if (id === "settings-move-animation") {
      this.setMoveAnimationMs(Number(value));
    } else if (id === "setup-source") {
      const nextExternal = value === "lichess" && this.lichessValid;
      this.setup.external = nextExternal;
      if (!nextExternal && this.setup.color !== "white" && this.setup.color !== "black") {
        this.setup.color = "white";
      }
      this.renderSetup();
      if (
        nextExternal &&
        this.lichessValid &&
        (this.setupMode === "sandbox" ||
          (this.setupMode === "career" && this.setup.careerMode === "casual"))
      ) {
        void this.refreshLichessGames();
      }
    } else if (id === "setup-color") {
      if (this.setup.external) {
        this.lichessAiColor =
          value === "white" || value === "black" ? value : "random";
        this.setup.color = value === "black" ? "black" : "white";
      } else if (this.setupMode === "sandbox") {
        this.setSandboxPlayerColor(value === "black" ? "black" : "white");
      } else {
        this.setup.color = value === "black" ? "black" : "white";
      }
      this.renderSetup();
    } else if (id === "setup-time" || id === "career-time" || id === "sandbox-time") {
      this.setup.timeKey = value;
      this.renderSetup();
    } else if (id === "career-opponent") {
      this.setup.opponentId = value;
      this.renderSetup();
    } else if (id === "sandbox-opponent") {
      const opponentColor = otherColor(this.setup.color);
      this.setSandboxSide(opponentColor, value);
      this.renderSetup();
    } else if (id === "lichess-ai-level") {
      this.lichessAiLevel = Math.max(1, Math.min(8, Number(value) || 2));
      this.renderSetup();
    } else if (id === "setup-lichess-opponent") {
      this.lichessCasualOpponent = value === "human" ? "human" : "ai";
      this.renderSetup();
      if (this.lichessCasualOpponent === "human") {
        void this.refreshLichessGames();
      }
    } else if (id === "puzzle-difficulty") {
      this.lichessPuzzleDifficulty = value;
      if (value === "custom" && !this.lichessPuzzleCustomTouched) {
        const accountRating = this.lichessAccount?.ratings?.puzzle;
        this.lichessPuzzleCustomRating = accountRating ?? 1500;
      }
      if (this.screen === "lichess-puzzles") this.renderLichessPuzzles();
    }
  }

  private connectEvents(): void {
    this.eventSource?.close();
    const source = new EventSource("/api/events");
    this.eventSource = source;
    source.onmessage = (event) => {
      let message: SseMessage;
      try {
        message = JSON.parse(event.data) as SseMessage;
      } catch {
        return;
      }
      if (message.type === "profile_updated") {
        void this.refreshOptions(false);
      } else if (
        message.type === "session_updated" ||
        message.type === "session_created" ||
        message.type === "reminder"
      ) {
        this.gameView?.handleSse(message);
      }
    };
  }

  private async refreshOptions(initial: boolean): Promise<void> {
    const options = await getChessOptions();
    this.options = options;
    if (options.lichess?.puzzle_stats) {
      this.puzzleStats = options.lichess.puzzle_stats;
    }
    if (!this.engineById(this.setup.opponentId)) {
      this.setup.opponentId =
        options.engines.find((item) => item.id === options.defaults.opponent_id)?.id ??
        options.engines[0]?.id ??
        "human";
    }
    if (initial || !this.casualTouched) {
      this.setup.casualRating = options.defaults.casual_rating;
    }
    for (const color of ["white", "black"] as const) {
      const side = this.setup.sandbox[color];
      if (side.sideId === "human") continue;
      if (!this.engineById(side.sideId)) {
        this.setup.sandbox[color] = defaultSandboxSide(
          color === "black" ? "stockfish19" : "human",
          this.engineById(color === "black" ? "stockfish19" : "human"),
        );
      }
    }
    if (initial) {
      const preferred =
        this.engineById(options.defaults.opponent_id) ?? this.engineById("stockfish19");
      if (preferred) {
        this.setup.sandbox[otherColor(this.setup.color)] = defaultSandboxSide(
          preferred.id,
          preferred,
        );
      }
    }
    if (this.screen === "select") this.renderSelect();
    else if (this.screen === "settings") this.renderSettings();
    else if (this.screen === "setup") {
      // Do not destroy a focused text field (e.g. while typing a Lichess
      // username) just because a background profile refresh arrived.
      const active = document.activeElement;
      const editing =
        active instanceof HTMLElement &&
        (active.tagName === "INPUT" || active.tagName === "TEXTAREA");
      if (!editing) this.renderSetup();
    } else if (this.screen === "game") this.gameView?.updateOptions(options);
  }

  private engineById(id: string): EngineRecord | undefined {
    return this.options?.engines.find((engine) => engine.id === id);
  }

  private async handleAppAction(action: string, el: HTMLElement): Promise<void> {
    if (action === "exit") {
      await this.exitApplication();
    } else if (action === "open-game") {
      await this.openGame(el.dataset.game ?? "chess");
    } else if (action === "open-settings") {
      await this.openSettings();
    } else if (action === "open-general-settings") {
      this.screen = "general-settings";
      this.renderGeneralSettings();
    } else if (action === "back-title") {
      await this.backToTitle();
    } else if (action === "back-select") {
      await this.backToSelect();
    } else if (action === "switch-mode") {
      await this.switchMode();
    } else if (action === "choose-mode") {
      this.setupMode = el.dataset.mode === "sandbox" ? "sandbox" : "career";
      this.screen = "setup";
      this.renderSetup();
      if (this.setup.external && this.lichessValid) {
        void this.refreshLichessGames();
      }
    } else if (action === "setup-source") {
      this.setup.external =
        el.dataset.source === "lichess" && this.lichessValid;
      this.renderSetup();
      if (this.setup.external) void this.refreshLichessGames();
    } else if (action === "setup-lichess-game") {
      this.lichessSelectedGameId = el.dataset.gameId ?? null;
      this.renderSetup();
    } else if (action === "setup-lichess-refresh") {
      await this.refreshLichessGames();
    } else if (action === "start-lichess-game") {
      await this.startExternalSelectedGame();
    } else if (action === "setup-lichess-challenge") {
      await this.startExternalChallenge();
    } else if (action === "setup-lichess-challenge-user") {
      await this.sendLichessChallenge();
    } else if (action === "setup-lichess-cancel-challenge") {
      this.stopPendingChallengePolling(true);
      if (this.screen === "setup") this.renderSetup();
    } else if (action === "resume-career") {
      await this.resumeCareer();
    } else if (action === "cselect-toggle") {
      this.toggleCselect(el.dataset.cselectId ?? "");
    } else if (action === "cselect-pick") {
      if (el.classList.contains("disabled")) return;
      this.pickCselect(
        el.dataset.cselectId ?? "",
        el.dataset.value ?? "",
        el.dataset.short ?? el.textContent?.trim() ?? "",
      );
    } else if (action === "career-mode") {
      this.setup.careerMode = el.dataset.careerMode === "casual" ? "casual" : "ranked";
      if (this.setup.careerMode === "ranked") {
        const current = this.engineById(this.setup.opponentId);
        if (!current || current.kind !== "uci") {
          const uci = this.options?.engines.find(
            (engine) => engine.kind === "uci" && engine.available,
          );
          if (uci) this.setup.opponentId = uci.id;
        }
      }
      this.renderSetup();
      if (
        this.setup.external &&
        this.lichessValid &&
        !(this.setup.careerMode === "ranked" && this.setupMode === "career")
      ) {
        void this.refreshLichessGames();
      }
    } else if (action === "start-game") {
      await this.startGame();
    } else if (action === "recommend-casual") {
      this.casualTouched = false;
      if (this.options) this.setup.casualRating = this.options.defaults.casual_rating;
      this.renderSetup();
    } else if (action === "reset-career") {
      if (window.confirm("确定要重置生涯等级分、统计与历史记录吗？")) {
        await this.resetCareer();
      }
    } else if (action === "reset-puzzle-stats") {
      if (!this.puzzleStatsResetArmed) {
        this.armPuzzleStatsReset();
        if (this.screen === "select") this.renderSelect();
        this.toast("请再次点击确认重置以清空谜题统计", "warning");
      } else if (window.confirm("确定要重置谜题统计数据吗？此操作不可恢复。")) {
        await this.resetPuzzleStats();
      } else {
        this.disarmPuzzleStatsReset();
        if (this.screen === "select") this.renderSelect();
      }
    } else if (action === "update-check") {
      await this.checkForUpdates();
    } else if (action === "update-install") {
      await this.installAvailableUpdate();
    } else if (action === "install-stockfish") {
      await this.installStockfish();
    } else if (action === "engine-add") {
      await this.addEngine();
    } else if (action === "engine-measure") {
      const id = el.dataset.engineId;
      if (id) await this.measureEngine(id);
    } else if (action === "engine-save") {
      const id = el.dataset.engineId;
      if (id) await this.saveEngineRating(id);
    } else if (action === "engine-remove") {
      const id = el.dataset.engineId;
      if (id) await this.removeEngine(id);
    } else if (action === "lichess-save-token") {
      await this.saveLichessToken();
    } else if (action === "lichess-clear-token") {
      await this.clearLichessToken();
    } else if (action === "open-lichess-puzzles") {
      await this.openLichessPuzzles();
    } else if (action === "lichess-puzzle") {
      await this.loadLichessPuzzle();
    } else if (action === "lichess-puzzle-retry") {
      await this.loadLichessPuzzle();
    } else if (action === "lichess-puzzle-hint") {
      await this.requestLichessPuzzleHint("piece");
    } else if (action === "lichess-puzzle-solution") {
      await this.requestLichessPuzzleHint("solution");
    }
  }

  private async exitApplication(): Promise<void> {
    try {
      await exitApp();
      this.screenRoot.innerHTML = `
        <div class="title-screen">
          <div class="title-card">
            <div class="title-logo">♞</div>
            <h1>MindSportsStudio</h1>
            <p class="title-sub">正在退出…</p>
          </div>
        </div>
      `;
    } catch (error) {
      this.toast(`退出失败：${(error as Error).message}`, "error");
      try {
        window.close();
      } catch {
        // ignore
      }
    }
  }

  private async closeActiveGame(requireConfirm = true): Promise<boolean> {
    if (!this.gameView) return true;
    const state = this.gameView.state;
    const keepCareer = state.mode === "career" && !state.game_over;
    if (
      requireConfirm &&
      !this.gameView.isOver &&
      !window.confirm(
        keepCareer
          ? "当前生涯对局尚未结束，确定要离开吗？（对局会自动保存，可稍后继续）"
          : "当前对局尚未结束，确定要离开吗？",
      )
    ) {
      return false;
    }
    const id = this.gameView.activeSessionId;
    this.gameView.destroy();
    this.gameView = null;
    if (!keepCareer) {
      try {
        await deleteSession(id);
      } catch {
        // session may already be closed
      }
    }
    return true;
  }

  private mountGameView(view: SessionView): void {
    if (!this.options) return;
    this.screen = "game";
    this.screenRoot.innerHTML = `<div id="chess-game-root"></div>`;
    const gameRoot = this.screenRoot.querySelector<HTMLElement>("#chess-game-root")!;
    this.gameView = new ChessGameView(
      gameRoot,
      this.options,
      view,
      {
        onSwitchMode: () => {
          void this.switchMode();
        },
        onBackTitle: () => {
          void this.backToTitle();
        },
        onReselectSandbox: () => {
          void this.reselectSandbox();
        },
        onReselectSetup: () => {
          void this.reselectSetup();
        },
        onGameOver: () => {
          void this.refreshOptions(false);
        },
      },
      this.moveAnimationMs,
      this.autoConfirmMove,
      this.boardSoundEnabled,
      this.moveAnnounceEnabled,
    );
    this.gameView.mount();
  }

  private async resumeCareer(): Promise<void> {
    const active = this.options?.active_career;
    if (!active) {
      await this.refreshOptions(false).catch(() => undefined);
      this.toast("没有可继续的生涯对局", "warning");
      return;
    }
    try {
      const view = await getSession(active.session_id);
      this.lastMode = "career";
      this.mountGameView(view);
    } catch (error) {
      this.toast(`无法继续生涯对局：${(error as Error).message}`, "error");
      await this.refreshOptions(false).catch(() => undefined);
    }
  }

  private async openGame(gameId: string): Promise<void> {
    if (gameId !== "chess") {
      this.toast("桥牌玩法尚未迁入，敬请期待", "warning");
      return;
    }
    this.screen = "select";
    try {
      await this.refreshOptions(false);
    } catch {
      this.renderSelect();
    }
    if (this.lichessToken && !this.lichessValid && !this.lichessTokenBusy) {
      void this.refreshLichessStatus();
    }
  }

  private async openSettings(): Promise<void> {
    if (!(await this.closeActiveGame(true))) return;
    this.screen = "settings";
    this.renderSettings();
    if (this.lichessToken && !this.lichessValid && !this.lichessTokenBusy) {
      void this.refreshLichessStatus();
    }
  }

  private async backToTitle(): Promise<void> {
    if (!(await this.closeActiveGame(this.screen === "game"))) return;
    this.screen = "title";
    this.renderTitle();
  }

  private async backToSelect(): Promise<void> {
    if (!(await this.closeActiveGame(this.screen === "game"))) return;
    this.screen = "select";
    this.renderSelect();
  }

  private async switchMode(): Promise<void> {
    if (!(await this.closeActiveGame(this.screen === "game"))) return;
    let current: UiMode = this.lastMode;
    if (this.screen === "setup") current = this.setupMode;
    const next: UiMode = current === "career" ? "sandbox" : "career";
    this.setupMode = next;
    this.lastMode = next;
    this.screen = "setup";
    this.renderSetup();
  }

  private async reselectSandbox(): Promise<void> {
    if (!(await this.closeActiveGame(false))) return;
    this.setupMode = "sandbox";
    this.lastMode = "sandbox";
    this.screen = "setup";
    this.renderSetup();
  }

  private async reselectSetup(): Promise<void> {
    if (!(await this.closeActiveGame(false))) return;
    this.setupMode = this.lastMode;
    this.screen = "setup";
    this.renderSetup();
  }

  private setSandboxSide(color: SideColor, sideId: string): void {
    const record = sideId === "human" ? undefined : this.engineById(sideId);
    this.setup.sandbox[color] = defaultSandboxSide(sideId, record);
  }

  private setSandboxPlayerColor(color: SideColor): void {
    const oldOpponent = this.setup.sandbox[otherColor(this.setup.color)];
    this.setup.color = color;
    this.setup.sandbox[color] = defaultSandboxSide("human");
    const opponentColor = otherColor(color);
    if (oldOpponent) {
      this.setup.sandbox[opponentColor] = { ...oldOpponent };
    } else {
      const fallback = this.engineById("stockfish19") ?? this.options?.engines[0];
      this.setup.sandbox[opponentColor] = defaultSandboxSide(
        fallback?.id ?? "human",
        fallback,
      );
    }
  }

  private handleSetupChange(target: HTMLInputElement): void {
    const field = target.dataset.field;
    if (!field) return;
    if (field === "sandbox-target-elo") {
      const color = target.dataset.color === "black" ? "black" : "white";
      this.setup.sandbox[color].targetElo = target.value;
    } else if (field === "sandbox-depth") {
      const color = target.dataset.color === "black" ? "black" : "white";
      this.setup.sandbox[color].depth = Number(target.value);
    } else if (field === "sandbox-time") {
      const color = target.dataset.color === "black" ? "black" : "white";
      this.setup.sandbox[color].timeLimit = Number(target.value);
    } else if (field === "start-fen") {
      this.setup.sandbox.startFen = target.value;
    } else if (field === "custom-minutes") {
      const value = Number(target.value);
      this.setup.customMinutes = Number.isFinite(value)
        ? Math.max(0, Math.min(600, value))
        : 10;
      this.renderSetup();
    } else if (field === "custom-increment") {
      const value = Number(target.value);
      this.setup.customIncrement = Number.isFinite(value)
        ? Math.max(0, Math.min(300, value))
        : 0;
      this.renderSetup();
    }
  }

  private updateCustomTimeSummary(): void {
    const el = this.root.querySelector<HTMLElement>("#custom-time-summary");
    if (el) el.textContent = this.customTimeSummary();
  }

  private handleSetupInput(target: HTMLInputElement): void {
    if (target.id === "setup-lichess-username") {
      this.lichessChallengeUsername = target.value;
      return;
    }
    if (
      target.dataset.field === "custom-minutes" ||
      target.dataset.field === "custom-increment"
    ) {
      const value = Number(target.value);
      if (target.dataset.field === "custom-minutes") {
        this.setup.customMinutes = Number.isFinite(value)
          ? Math.max(0, Math.min(600, value))
          : 10;
      } else {
        this.setup.customIncrement = Number.isFinite(value)
          ? Math.max(0, Math.min(300, value))
          : 0;
      }
      this.updateCustomTimeSummary();
    } else if (target.dataset.field === "casual-rating") {
      this.setup.casualRating = Number(target.value);
      this.casualTouched = true;
      const label = this.root.querySelector<HTMLElement>("#casual-rating-value");
      if (label) label.textContent = String(this.setup.casualRating);
    } else if (target.dataset.field === "sandbox-skill") {
      const color = target.dataset.color === "black" ? "black" : "white";
      this.setup.sandbox[color].skill = Number(target.value);
      const label = this.root.querySelector<HTMLElement>(`#skill-value-${color}`);
      if (label) label.textContent = String(this.setup.sandbox[color].skill);
    } else if (target.dataset.field === "start-fen") {
      this.setup.sandbox.startFen = target.value;
    }
  }

  private timeConfig(): Record<string, unknown> {
    const correspondence = {
      time_mode: "correspondence",
      clock_minutes: 0,
      clock_increment: 0,
      move_reminder: 0,
    };
    if (!this.options || this.setup.timeKey === "none") return correspondence;
    if (this.setup.timeKey === "custom") {
      const { minutes, increment } = this.customTimeValues();
      if (minutes <= 0) return correspondence;
      return {
        time_mode: "realtime",
        clock_minutes: minutes,
        clock_increment: increment,
        move_reminder: defaultReminderForTime(minutes, increment),
      };
    }
    const tc = this.options.time_controls.find(
      (item) => item.key === this.setup.timeKey,
    );
    if (!tc) return correspondence;
    return {
      time_mode: "realtime",
      clock_minutes: tc.minutes,
      clock_increment: tc.increment,
      move_reminder: tc.reminder,
    };
  }

  private sandboxSideConfig(color: SideColor): Record<string, unknown> {
    const side = this.setup.sandbox[color];
    if (side.sideId === "human") {
      return { id: "human", name: "玩家" };
    }
    const record = this.engineById(side.sideId);
    const strength: Partial<EngineStrength> = {
      skill_level: Math.max(0, Math.min(20, Number(side.skill))),
      depth: Math.max(0, Math.min(30, Number(side.depth))),
      time_limit: Math.max(0.01, Math.min(30, Number(side.timeLimit))),
    };
    let rating: number | undefined;
    if (record?.kind === "uci") {
      if (side.targetElo.trim() === "") {
        strength.target_elo = null;
      } else {
        const elo = Math.max(400, Math.min(3500, Number(side.targetElo)));
        strength.target_elo = elo;
        rating = elo;
      }
    }
    return {
      id: side.sideId,
      name: record?.name ?? side.sideId,
      strength,
      rating: rating ?? record?.rating,
    };
  }

  private buildConfig(): Record<string, unknown> {
    const time = this.timeConfig();
    if (this.setupMode === "career") {
      const config: Record<string, unknown> = {
        mode: "career",
        career_mode: this.setup.careerMode,
        opponent_id: this.setup.opponentId,
        player_color: this.setup.color,
        player_name: "玩家",
        ...time,
      };
      if (this.setup.careerMode === "casual") {
        config.casual_rating = Math.round(this.setup.casualRating);
      }
      return config;
    }
    return {
      mode: "sandbox",
      player_color: this.setup.color,
      start_fen: this.setup.sandbox.startFen.trim(),
      sandbox: {
        white: this.sandboxSideConfig("white"),
        black: this.sandboxSideConfig("black"),
        flipped: this.setup.color === "black",
      },
      ...time,
    };
  }

  private async startGame(): Promise<void> {
    if (this.starting || !this.options) return;
    this.starting = true;
    try {
      if (this.gameView) await this.closeActiveGame(false);
      const view: SessionView = await createChessSession(this.buildConfig());
      this.lastMode = this.setupMode;
      this.mountGameView(view);
      if (this.setupMode === "career") {
        void this.refreshOptions(false);
      }
    } catch (error) {
      this.toast(`无法开始对局：${(error as Error).message}`, "error");
    } finally {
      this.starting = false;
    }
  }

  private buildExternalConfig(extra: Record<string, unknown>): Record<string, unknown> {
    const base: Record<string, unknown> =
      this.setupMode === "career"
        ? {
            mode: "career",
            career_mode: this.setup.careerMode,
            player_name: "玩家",
          }
        : { mode: "sandbox" };
    return { ...base, external: "lichess", ...extra };
  }

  private async startExternalSession(extra: Record<string, unknown>): Promise<void> {
    if (this.starting) return;
    if (!this.lichessValid) {
      this.toast("请先在设置中配置并验证有效的 Lichess API Token", "warning");
      return;
    }
    this.starting = true;
    try {
      if (this.gameView) await this.closeActiveGame(false);
      const view: SessionView = await createChessSession(
        this.buildExternalConfig(extra),
      );
      this.lastMode = this.setupMode;
      this.mountGameView(view);
    } catch (error) {
      this.toast(`无法开始 Lichess 外部对局：${(error as Error).message}`, "error");
      if (this.screen === "setup") this.renderSetup();
    } finally {
      this.starting = false;
    }
  }

  private async startExternalSelectedGame(): Promise<void> {
    const gameId = this.lichessSelectedGameId;
    if (!gameId) {
      this.toast("请先选择一个进行中的 Lichess 对局", "warning");
      return;
    }
    await this.startExternalSession({ lichess_game_id: gameId });
  }

  private rankedLichessLevel(): number {
    return (
      this.options?.lichess?.ranked_ai_level ??
      lichessLevelForRating(this.options?.career.rating ?? 1500)
    );
  }

  private lichessLevelEstimate(level: number): number {
    return Number(
      this.options?.lichess?.ai_level_estimates?.[String(level)] ??
        LICHESS_LEVEL_ESTIMATES[level] ??
        1500,
    );
  }

  private async startExternalChallenge(): Promise<void> {
    const time = this.timeConfig();
    if (
      time.time_mode !== "realtime" ||
      Number(time.clock_minutes ?? 0) <= 0
    ) {
      this.toast(
        "与 Lichess 电脑对局需要选择限时时间控制（预设或自定义）",
        "warning",
      );
      return;
    }
    const rankedAuto =
      this.setupMode === "career" && this.setup.careerMode === "ranked";
    await this.startExternalSession({
      lichess_challenge: {
        level: rankedAuto ? this.rankedLichessLevel() : this.lichessAiLevel,
        minutes: Number(time.clock_minutes),
        increment: Number(time.clock_increment ?? 0),
        color: this.lichessAiColor,
      },
    });
  }

  // ------------------------------------------------------------------ title
  private renderTitle(): void {
    this.screen = "title";
    const chess = this.catalog.find((item) => item.id === "chess");
    const bridge = this.catalog.find((item) => item.id === "bridge");
    const chessAvailable = chess?.available ?? true;
    const bridgeAvailable = bridge?.available ?? false;
    this.screenRoot.innerHTML = `
      <div class="title-screen">
        <div class="title-card">
          <div class="title-logo" aria-hidden="true">♞</div>
          <h1>MindSportsStudio</h1>
          <p class="title-sub">多棋牌桌面平台 · 智力运动</p>
          <div class="title-games">
            <button type="button" class="game-tile" data-app-action="open-game" data-game="chess" ${
              chessAvailable ? "" : "disabled"
            }>
              <span class="game-tile-icon">♞</span>
              <span class="game-tile-text">
                <strong>国际象棋</strong>
                <small>${escapeHtml(chess?.note ?? "生涯模式 · 自由模式 · 引擎分析")}</small>
              </span>
            </button>
            <button type="button" class="game-tile ${bridgeAvailable ? "" : "coming"}" data-app-action="open-game" data-game="bridge">
              <span class="game-tile-icon">♣</span>
              <span class="game-tile-text">
                <strong>桥牌</strong>
                <small>${escapeHtml(bridge?.note ?? "即将推出")}</small>
              </span>
              ${bridgeAvailable ? "" : `<span class="badge">即将推出</span>`}
            </button>
          </div>
          <div class="title-actions">
            <button type="button" class="secondary" data-app-action="open-general-settings">通用设置</button>
            <button type="button" class="exit-btn secondary" data-app-action="exit">退出</button>
          </div>
        </div>
      </div>
    `;
  }

  // ---------------------------------------------------------------- select
  private renderSelect(): void {
    this.screen = "select";
    if (!this.puzzleStats && !this.puzzleStatsLoading) {
      void this.loadPuzzleStats();
    }
    const career = this.options?.career;
    const active = this.options?.active_career ?? null;
    this.screenRoot.innerHTML = `
      <div class="page-shell">
        <header class="page-header">
          <div class="page-brand">
            <span class="brand-mark small-mark">♞</span>
            <div>
              <h2>国际象棋</h2>
              <div class="subtitle">选择模式，开始对局</div>
            </div>
          </div>
          <div class="header-actions">
            <button type="button" class="secondary small" data-app-action="back-title">返回标题界面</button>
          </div>
        </header>
        <main class="select-layout">
          <section class="select-side">
            ${active ? this.activeCareerHtml(active) : ""}
            <div class="mode-cards">
              <button type="button" class="mode-card career" data-app-action="choose-mode" data-mode="career">
                <span class="mode-icon">🏆</span>
                <span>
                  <strong>生涯模式</strong>
                  <small>排位 / 休闲对局，记录详细生涯数据；对局结束后可回放评注</small>
                </span>
              </button>
              <button type="button" class="mode-card sandbox" data-app-action="choose-mode" data-mode="sandbox">
                <span class="mode-icon">♟</span>
                <span>
                  <strong>自由模式</strong>
                  <small>自由配置双方、棋力与初始局面；可提示、可分析、可随时开始下一局</small>
                </span>
              </button>
              <button type="button" class="mode-card puzzle" data-app-action="open-lichess-puzzles">
                <span class="mode-icon">🧩</span>
                <span>
                  <strong>Lichess 谜题</strong>
                  <small>独立谜题页面：按难度匹配 Lichess 谜题，在本地棋盘上逐步解题${
                    this.lichessValid
                      ? this.lichessAccount?.username
                        ? `（已连接 ${escapeHtml(this.lichessAccount.username)}）`
                        : "（已连接 Lichess）"
                      : "（需在设置中验证 Lichess API Token）"
                  }</small>
                </span>
              </button>
              <button type="button" class="mode-card settings" data-app-action="open-settings">
                <span class="mode-icon">⚙</span>
                <span>
                  <strong>设置</strong>
                  <small>引擎管理、Lichess API Token、自定义引擎等级分校准与界面偏好</small>
                </span>
              </button>
            </div>
            <div class="info-box compact">
              当前等级分 <b>${career?.rating ?? "—"}</b>
              · 最高 <b>${career?.peak_rating ?? "—"}</b>
              · 连胜 <b>${Math.max(0, career?.streak ?? 0)}</b>
              · 生涯对局 <b>${career?.games ?? 0}</b>
            </div>
          </section>
          <section class="career-overview" id="career-overview">
            ${this.careerOverviewHtml(this.options?.career, this.options?.history ?? [])}
            ${this.puzzleStatsHtml()}
          </section>
        </main>
      </div>
    `;
  }

  private activeCareerHtml(active: ActiveCareer): string {
    const modeLabel = active.career_mode === "ranked" ? "排位" : "休闲";
    const colorLabel = active.player_color === "white" ? "执白" : "执黑";
    const turnLabel = active.turn === "white" ? "白方" : "黑方";
    return `
      <div class="resume-card">
        <div class="resume-head">
          <span class="badge accent">未完成的生涯对局</span>
          <span class="muted small">${modeLabel} · ${colorLabel}</span>
        </div>
        <div class="resume-main">
          <strong>${escapeHtml(active.opponent_name)}</strong>
          <span class="muted small">已走 ${active.moves} 步 · 当前${turnLabel}行棋</span>
        </div>
        <button type="button" class="primary" data-app-action="resume-career">继续生涯对局</button>
      </div>
    `;
  }

  private careerOverviewHtml(career: CareerRecord | undefined, history: HistoryEntry[]): string {
    if (!career) {
      return `<div class="panel"><div class="muted">加载生涯数据中…</div></div>`;
    }
    const stats = career.stats;
    const played = career.wins + career.losses + career.draws;
    const winRate = played > 0 ? Math.round((career.wins / played) * 100) : 0;
    const historyHtml =
      history.length === 0
        ? `<div class="muted">暂无对局记录</div>`
        : history
            .slice(0, 20)
            .map((entry) => this.historyRowHtml(entry))
            .join("");
    const recordRow = (label: string, value: string): string =>
      `<div class="stat-line"><span>${escapeHtml(label)}</span><b>${value}</b></div>`;
    const avgCp =
      stats?.avg_cp_loss !== null && stats?.avg_cp_loss !== undefined
        ? formatAverageCp(stats.avg_cp_loss)
        : "—（需要引擎分析）";
    return `
      <div class="panel career-panel">
        <div class="panel-head">
          <h2>生涯数据</h2>
          <button type="button" class="link-btn" data-app-action="reset-career">重置生涯数据</button>
        </div>
        <div class="muted small panel-note" style="margin: -4px 0 10px">
          详细统计按排位对局累计；休闲对局可在“最近对局”中展开查看本局详情。
        </div>
        <div class="rating-card">
          <div>
            <div class="rating-label">当前等级分</div>
            <div class="rating-value">${career.rating}</div>
          </div>
          <div class="rating-side">
            <div>最高 ${career.peak_rating}</div>
            <div>连胜 ${Math.max(0, career.streak)} · 最佳 ${career.best_streak}</div>
          </div>
        </div>
        <div class="stat-grid five">
          <div class="stat"><span>排位场次</span><b>${career.games}</b></div>
          <div class="stat"><span>胜</span><b>${career.wins}</b></div>
          <div class="stat"><span>和</span><b>${career.draws}</b></div>
          <div class="stat"><span>负</span><b>${career.losses}</b></div>
          <div class="stat"><span>胜率</span><b>${winRate}%</b></div>
        </div>

        <details class="career-fold" open>
          <summary class="subhead">胜负和明细</summary>
          <div class="career-section">
            ${recordRow(
              "胜局（白 / 黑）",
              `${career.wins}（白 ${stats?.wins_white ?? 0} / 黑 ${stats?.wins_black ?? 0}）`,
            )}
            ${recordRow("胜局方式", reasonBreakdown(stats?.wins_by_reason))}
            ${recordRow("败局方式", reasonBreakdown(stats?.losses_by_reason))}
            ${recordRow("和局方式", reasonBreakdown(stats?.draws_by_reason))}
          </div>
        </details>

        <details class="career-fold" open>
          <summary class="subhead">着子与吃子</summary>
          <div class="career-section">
            ${recordRow(
              `着子 ${stats?.moves ?? 0}`,
              breakdownText(stats?.moves_by_piece, PIECE_ORDER),
            )}
            ${recordRow(
              `吃子 ${stats?.captures ?? 0}`,
              breakdownText(stats?.captures_by_piece, CAPTURE_ORDER),
            )}
            ${recordRow(
              `被吃子 ${stats?.lost_pieces ?? 0}`,
              breakdownText(stats?.lost_by_piece, CAPTURE_ORDER),
            )}
            ${recordRow(
              "过路兵 / 王车易位",
              `吃过路兵 ${stats?.en_passant ?? 0} · 王翼 ${stats?.castle_kingside ?? 0} · 后翼 ${
                stats?.castle_queenside ?? 0
              }`,
            )}
            ${recordRow(
              `兵升变 ${stats?.promotions ?? 0}`,
              breakdownText(stats?.promotions_by_piece, PROMO_ORDER),
            )}
            ${recordRow(
              "将军 / 被将军 / 悔棋",
              `${stats?.checks_given ?? 0} / ${stats?.times_checked ?? 0} / ${stats?.undos ?? 0}`,
            )}
          </div>
        </details>

        <details class="career-fold" open>
          <summary class="subhead">着法评注</summary>
          <div class="career-section">
            ${recordRow("评注统计", annotationBreakdown(stats?.annotations))}
          </div>
        </details>

        <details class="career-fold" open>
          <summary class="subhead">时间与效率</summary>
          <div class="career-section">
            ${recordRow("平均厘兵损失", escapeHtml(avgCp))}
            ${recordRow("平均着子时间", formatSeconds(stats?.avg_move_time_ms ?? null))}
            ${recordRow("平均棋局时长", formatSeconds(stats?.avg_game_duration_ms ?? null))}
            ${recordRow(
              "思考总时长（己方 / 对方）",
              `${formatSeconds(stats?.player_think_ms ?? 0)} / ${formatSeconds(
                stats?.opponent_think_ms ?? 0,
              )}`,
            )}
            ${recordRow(
              "半回合最长 / 最短",
              `${formatSeconds(stats?.longest_move_ms ?? 0)} / ${formatSeconds(
                stats?.shortest_move_ms ?? null,
              )}`,
            )}
          </div>
        </details>

        <details class="career-fold" open>
          <summary class="subhead">历史记录</summary>
          <div class="career-section">
            ${recordRow(
              "胜局最大劣势（被扳回）",
              `${stats?.best_comeback_cp ?? 0} 厘兵（${formatCp(stats?.best_comeback_cp ?? 0)}）`,
            )}
            ${recordRow(
              "败局最大优势（被逆转）",
              `${stats?.worst_blown_lead_cp ?? 0} 厘兵（${formatCp(stats?.worst_blown_lead_cp ?? 0)}）`,
            )}
            ${recordRow(
              "单步最大优势提升",
              `${stats?.max_move_gain_cp ?? 0} 厘兵（${formatCp(stats?.max_move_gain_cp ?? 0)}）`,
            )}
            ${recordRow(
              "单步最大劣势损失",
              `${stats?.max_move_loss_cp ?? 0} 厘兵（${formatCp(-(stats?.max_move_loss_cp ?? 0))}）`,
            )}
          </div>
        </details>

        <details class="career-fold" open>
          <summary class="subhead">最近对局</summary>
          <div class="history-list tall">${historyHtml}</div>
        </details>
      </div>
    `;
  }

  private historyRowHtml(entry: HistoryEntry): string {
    const modeLabel =
      entry.mode === "ranked" ? "排位" : entry.mode === "casual" ? "休闲" : "沙盒";
    const resultLabel =
      entry.result === "win" ? "胜" : entry.result === "loss" ? "负" : "和";
    const delta = entry.mode === "ranked" ? `${entry.delta > 0 ? "+" : ""}${entry.delta}` : "±0";
    const date = new Date(entry.played_at).toLocaleString("zh-CN", {
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
    const stats = entry.stats;
    const detail = stats
      ? `
        <details class="history-details">
          <summary>本局详情</summary>
          <div class="history-stats">
            <div>着子 ${stats.moves ?? 0}（${escapeHtml(
              breakdownText(stats.moves_by_piece, PIECE_ORDER),
            )}）</div>
            <div>吃子 ${stats.captures ?? 0}（${escapeHtml(
              breakdownText(stats.captures_by_piece, CAPTURE_ORDER),
            )}） · 被吃 ${stats.lost_pieces ?? 0}</div>
            <div>易位 王翼 ${stats.castle_kingside ?? 0} / 后翼 ${
              stats.castle_queenside ?? 0
            } · 过路兵 ${stats.en_passant ?? 0} · 升变 ${stats.promotions ?? 0}</div>
            <div>将军 ${stats.checks_given ?? 0} · 被将军 ${stats.times_checked ?? 0} · 悔棋 ${
              stats.undos ?? 0
            }</div>
            <div>评注：${escapeHtml(annotationBreakdown(stats.annotations))}</div>
            <div>平均损失 ${
              stats.avg_cp_loss !== null && stats.avg_cp_loss !== undefined
                ? `${Number(stats.avg_cp_loss).toFixed(1)} 厘兵`
                : "—"
            } · 着子时间 ${formatSeconds(stats.avg_move_time_ms ?? null)} · 用时 ${formatSeconds(
              stats.game_duration_ms ?? null,
            )}</div>
          </div>
        </details>
      `
      : "";
    return `
      <div class="history-row">
        <div class="history-main">
          <span class="result-tag ${entry.result}">${resultLabel}</span>
          <span class="badge">${modeLabel}</span>
          <strong>${escapeHtml(entry.opponent_name)}</strong>
          <span class="muted small">执${entry.player_color === "white" ? "白" : "黑"} · ${escapeHtml(
            reasonLabel(entry.reason),
          )}</span>
        </div>
        <div class="history-meta">
          <span>${escapeHtml(date)}</span>
          <span class="delta ${entry.delta > 0 ? "plus" : entry.delta < 0 ? "minus" : ""}">${delta}</span>
        </div>
        ${detail}
      </div>
    `;
  }

  // ---------------------------------------------------------------- setup
  private renderSetup(): void {
    this.screen = "setup";
    if (this.lichessPendingChallenge && this.lichessPendingTimer === null) {
      this.startPendingChallengePolling();
    }
    const mode = this.setupMode;
    let body = `<div class="muted">加载对局配置中…</div>`;
    if (this.options) {
      body =
        mode === "career"
          ? this.careerSetupHtml(this.options)
          : this.sandboxSetupHtml(this.options);
    }
    this.screenRoot.innerHTML = `
      <div class="page-shell">
        <header class="page-header">
          <div class="page-brand">
            <span class="brand-mark small-mark">♞</span>
            <div>
              <h2>${mode === "career" ? "生涯模式" : "自由模式（沙盒）"}</h2>
              <div class="subtitle">配置对局后开始</div>
            </div>
          </div>
          <div class="header-actions">
            <button type="button" class="secondary small" data-app-action="back-select">返回选择页</button>
            <button type="button" class="secondary small" data-app-action="back-title">返回标题界面</button>
          </div>
        </header>
        <main class="setup-page">
          <div class="panel setup-panel">${body}</div>
        </main>
      </div>
    `;
  }

  private timeSelectOptions(): CSelectOption[] {
    const options = this.options;
    const list: CSelectOption[] = [
      { value: "none", label: "通讯棋（不限时）", short: "不限时" },
    ];
    for (const tc of options?.time_controls ?? []) {
      list.push({
        value: tc.key,
        label: `${tc.key} · ${TIME_CATEGORY_LABELS[tc.category] ?? tc.category}`,
        short: tc.key,
      });
    }
    list.push({ value: "custom", label: "自定义时间…", short: "自定义" });
    return list;
  }

  private customTimeValues(): { minutes: number; increment: number } {
    const minutes = Number(this.setup.customMinutes);
    const increment = Number(this.setup.customIncrement);
    return {
      minutes: Number.isFinite(minutes) ? Math.max(0, Math.min(600, minutes)) : 10,
      increment: Number.isFinite(increment)
        ? Math.max(0, Math.min(300, increment))
        : 0,
    };
  }

  private customTimeSummary(): string {
    const { minutes, increment } = this.customTimeValues();
    if (minutes <= 0) return "通讯棋（不限时）";
    const estimate = minutes + increment * (2 / 3);
    const category =
      estimate < 3
        ? "bullet"
        : estimate < 8
          ? "blitz"
          : estimate < 25
            ? "rapid"
            : "classical";
    return `${minutes} 分钟 + ${increment} 秒/步 · ${
      TIME_CATEGORY_LABELS[category] ?? category
    } · 思考提醒 ${defaultReminderForTime(minutes, increment)} 秒`;
  }

  private customTimeHtml(): string {
    const { minutes, increment } = this.customTimeValues();
    return `
      <div class="custom-time-box">
        <div class="lichess-form-grid two">
          <div class="field compact">
            <label for="custom-minutes">基础时间（分钟）</label>
            <input id="custom-minutes" type="number" min="0" max="600" step="0.5" value="${minutes}" data-field="custom-minutes" />
          </div>
          <div class="field compact">
            <label for="custom-increment">每步加秒（秒）</label>
            <input id="custom-increment" type="number" min="0" max="300" step="1" value="${increment}" data-field="custom-increment" />
          </div>
        </div>
        <div class="muted small" id="custom-time-summary">${escapeHtml(
          this.customTimeSummary(),
        )}</div>
      </div>
    `;
  }

  private timeControlFieldHtml(note = ""): string {
    return `
      <div class="field">
        <label>时间控制</label>
        ${cselectHtml("setup-time", this.setup.timeKey, this.timeSelectOptions())}
        ${this.setup.timeKey === "custom" ? this.customTimeHtml() : ""}
        ${note ? `<div class="muted small">${escapeHtml(note)}</div>` : ""}
      </div>
    `;
  }

  private sourceSelectFieldHtml(): string {
    const sourceOptions: CSelectOption[] = [
      { value: "local", label: "本地对局", short: "本地对局" },
      {
        value: "lichess",
        label: this.lichessValid
          ? "Lichess 外部对弈"
          : "Lichess 外部对弈（需先在设置中验证 Token）",
        short: this.lichessValid ? "Lichess 外部对弈" : "Lichess（不可用）",
        disabled: !this.lichessValid,
      },
    ];
    return `
      <div class="field">
        <label>对局来源</label>
        ${cselectHtml(
          "setup-source",
          this.setup.external ? "lichess" : "local",
          sourceOptions,
        )}
        <div class="setup-source-note">
          <span class="badge ${this.lichessValid ? "accent" : ""}">${
            this.lichessValid
              ? `Lichess 已连接${
                  this.lichessAccount?.username
                    ? ` · ${escapeHtml(this.lichessAccount.username)}`
                    : ""
                }`
              : this.lichessTokenBusy
                ? "验证 Lichess Token 中…"
                : "Lichess 未验证"
          }</span>
          ${
            !this.lichessValid
              ? `<button type="button" class="small secondary" data-app-action="open-settings">配置 Lichess Token</button>`
              : ""
          }
        </div>
      </div>
    `;
  }

  private setupColorFieldHtml(): string {
    const colorOptions: CSelectOption[] = this.setup.external
      ? [
          { value: "random", label: "随机执子", short: "随机" },
          { value: "white", label: "执白（先手）", short: "执白" },
          { value: "black", label: "执黑（后手）", short: "执黑" },
        ]
      : [
          { value: "white", label: "执白（先手）", short: "执白" },
          { value: "black", label: "执黑（后手）", short: "执黑" },
        ];
    const value = this.setup.external ? this.lichessAiColor : this.setup.color;
    const note = this.setup.external
      ? this.setupUsesLichessAi()
        ? "执子用于与 Lichess 电脑的对局。"
        : "发起挑战时使用所选执子（随机/白/黑）；选择进行中的 Lichess 对局时将自动使用你在该局中的执子。"
      : "";
    return `
      <div class="field">
        <label>执棋</label>
        ${cselectHtml("setup-color", value, colorOptions)}
        ${note ? `<div class="muted small">${escapeHtml(note)}</div>` : ""}
      </div>
    `;
  }

  private lichessGamesListHtml(): string {
    const gamesHtml =
      this.lichessGames.length === 0
        ? `<div class="muted small">${
            this.lichessGamesBusy
              ? "正在读取进行中的 Lichess 对局…"
              : "暂无进行中的 Lichess 对局，请先在 lichess.org 创建或开始一局。"
          }</div>`
        : this.lichessGames
            .map((game) => {
              const selected = game.id === this.lichessSelectedGameId;
              return `
                <button type="button" class="lichess-row selectable ${
                  selected ? "selected" : ""
                }" data-app-action="setup-lichess-game" data-game-id="${escapeHtml(
                  game.id,
                )}">
                  <span class="lichess-row-main">
                    <span class="badge">${escapeHtml(sideLabel(game.color))}</span>
                    <strong>${escapeHtml(game.opponent.name)}</strong>
                    <span class="muted small">${escapeHtml(
                      game.speed ?? game.perf ?? game.variant ?? "standard",
                    )}${game.rated ? " · 计分" : ""}${
                      game.opponent.rating ? ` · ${game.opponent.rating}` : ""
                    }</span>
                  </span>
                  <span class="badge ${game.is_my_turn ? "accent" : ""}">${
                    selected ? "已选择" : game.is_my_turn ? "你的回合" : "等待对手"
                  }</span>
                </button>
              `;
            })
            .join("");
    return `
      <div class="panel-head">
        <h3 class="subhead">进行中的 Lichess 对局</h3>
        <div class="panel-head-actions">
          <button type="button" class="secondary small" data-app-action="setup-lichess-refresh" ${
            this.lichessGamesBusy ? "disabled" : ""
          }>${this.lichessGamesBusy ? "刷新中…" : "刷新"}</button>
        </div>
      </div>
      <div class="lichess-list">${gamesHtml}</div>
    `;
  }

  private setupUsesLichessAi(): boolean {
    if (this.setupMode !== "career") return false;
    if (this.setup.careerMode === "ranked") return true;
    return this.lichessCasualOpponent === "ai";
  }

  private startButtonHtml(): string {
    if (!this.setup.external) {
      return `<button type="button" class="primary wide" data-app-action="start-game" ${
        this.starting ? "disabled" : ""
      }>${this.setupMode === "career" ? "开始对局" : "开始自由对局"}</button>`;
    }
    if (this.setupUsesLichessAi()) {
      const ranked = this.setup.careerMode === "ranked";
      const level = ranked ? this.rankedLichessLevel() : this.lichessAiLevel;
      const estimate = this.lichessLevelEstimate(level);
      const realtime = this.timeConfig().time_mode === "realtime";
      const disabled = !this.lichessValid || this.starting || !realtime;
      return `
        <button type="button" class="primary wide" data-app-action="setup-lichess-challenge" ${
          disabled ? "disabled" : ""
        }>开始 Lichess ${ranked ? "排位" : "休闲"}电脑对局（${
          ranked ? "自动等级" : "等级"
        } ${level}，评分约 ${estimate}）</button>
        ${
          !realtime
            ? `<div class="notice warning">请先选择限时时间控制（预设或自定义），Lichess 电脑对局不支持不限时。</div>`
            : ""
        }
      `;
    }
    const canStart =
      this.lichessValid && !this.starting && Boolean(this.lichessSelectedGameId);
    return `<button type="button" class="primary wide" data-app-action="start-lichess-game" ${
      canStart ? "" : "disabled"
    }>开始所选 Lichess 对局</button>`;
  }

  private careerSetupHtml(options: ChessOptions): string {
    const ranked = this.setup.careerMode === "ranked";
    const modeTabs = `
      <div class="sub-tabs">
        <button type="button" class="${ranked ? "active" : ""}" data-app-action="career-mode" data-career-mode="ranked">排位赛</button>
        <button type="button" class="${!ranked ? "active" : ""}" data-app-action="career-mode" data-career-mode="casual">休闲赛</button>
      </div>
    `;
    const recommended = options.defaults.recommended_elo;
    let opponentHtml = "";
    if (this.setup.external) {
      if (ranked) {
        const level = this.rankedLichessLevel();
        const estimate = this.lichessLevelEstimate(level);
        opponentHtml = `
          <div class="field">
            <label>对手棋力</label>
            <div class="readonly-value">Lichess 电脑 · 自动等级 ${level}（参考评分约 ${estimate}）</div>
            <div class="muted small">排位赛按当前等级分 <b>${options.career.rating}</b> 自动匹配 Lichess Stockfish 等级；走子与认输通过 Board API 提交，结果计入排位等级分与生涯统计。</div>
          </div>
        `;
      } else {
        const opponentSelect = `
          <div class="field">
            <label>对手棋力</label>
            ${cselectHtml("setup-lichess-opponent", this.lichessCasualOpponent, [
              {
                value: "ai",
                label: "Lichess 电脑（可选等级 1–8）",
                short: "Lichess 电脑",
              },
              {
                value: "human",
                label: "人类对手（Lichess 用户）",
                short: "人类对手",
              },
            ])}
          </div>
        `;
        if (this.lichessCasualOpponent === "ai") {
          const level = this.lichessAiLevel;
          const estimate = this.lichessLevelEstimate(level);
          const levelOptions: CSelectOption[] = Array.from({ length: 8 }, (_, index) => {
            const value = index + 1;
            return {
              value: String(value),
              label: `等级 ${value}（参考评分约 ${this.lichessLevelEstimate(value)}）`,
              short: `等级 ${value}`,
            };
          });
          opponentHtml = `
            ${opponentSelect}
            <div class="field">
              <label>Lichess 电脑等级</label>
              ${cselectHtml("lichess-ai-level", String(level), levelOptions)}
              <div class="muted small">当前等级 ${level}（参考评分约 ${estimate}）；休闲赛不改变等级分，对局结果与详细统计仍计入“最近对局”记录。</div>
            </div>
          `;
        } else {
          opponentHtml = `
            ${opponentSelect}
            <div class="field">
              <div class="readonly-value">人类对手（Lichess 外部对弈）</div>
              <div class="muted small">休闲赛不改变等级分，对局结果与详细统计仍计入“最近对局”记录；可发起不限时挑战或附着进行中的 Lichess 对局。</div>
            </div>
            ${this.lichessHumanChallengeHtml()}
            ${this.lichessGamesListHtml()}
          `;
        }
      }
    } else {
      const careerEngines = ranked
        ? options.engines.filter((engine) => engine.kind === "uci")
        : options.engines;
      const engineOptions: CSelectOption[] = careerEngines.map((engine) => ({
        value: engine.id,
        label: `${engine.name} · ${engine.kind === "builtin" ? "内置" : "UCI"} · ${
          engine.rating
        }${engine.available ? "" : "（不可用）"}`,
        disabled: !engine.available,
      }));
      const selectedEngine = options.engines.find(
        (engine) => engine.id === this.setup.opponentId,
      );
      const strengthControls = ranked
        ? `<div class="info-box">
            排位赛会改变等级分，机器棋力由你的等级分决定：当前等级分 <b>${options.career.rating}</b>，
            匹配参考强度约 <b>${recommended}</b>（UCI_Elo 会自动限制在 Stockfish 范围内）。
            生涯模式对局中禁用提示与引擎分析，对局结束后可查看分析与回放评注。
          </div>`
        : selectedEngine?.kind === "builtin"
          ? `<div class="info-box">
              休闲赛不改变等级分。${escapeHtml(
                selectedEngine.name,
              )} 是内置固定棋力引擎（参考等级分 ${selectedEngine.rating}）；
              若想按等级分调节机器棋力，请选择 Stockfish 19 或自定义 UCI 引擎。
            </div>`
          : `<div class="field">
            <label for="casual-rating">机器棋力（参考等级分）</label>
            <div class="range-row">
              <input id="casual-rating" type="range" min="1320" max="3190" step="10" value="${this.setup.casualRating}" data-field="casual-rating" />
              <span id="casual-rating-value" class="rating-badge">${this.setup.casualRating}</span>
            </div>
            <div class="range-meta">
              <span class="muted">默认推荐：${recommended}（按你的等级分 ${options.career.rating}）</span>
              <button type="button" class="link-btn" data-app-action="recommend-casual">使用推荐值</button>
            </div>
            <div class="muted small">休闲赛不改变等级分，可按 UCI_Elo 范围（1320–3190）自由选择机器棋力；内置随机/贪心/Minimax 棋力固定。</div>
          </div>`;
      opponentHtml = `
        <div class="field">
          <label>对手棋力</label>
          ${cselectHtml("career-opponent", this.setup.opponentId, engineOptions)}
        </div>
        ${strengthControls}
      `;
    }
    const missingStockfish =
      !this.setup.external && !options.stockfish.available
        ? `<div class="notice warning">
            <div>未检测到内置 Stockfish ${escapeHtml(
              options.stockfish.version,
            )}。可前往设置下载官方二进制或管理引擎。</div>
            <button type="button" class="small" data-app-action="open-settings">前往设置管理引擎</button>
          </div>`
        : "";
    const timeNote = this.setup.external
      ? this.setupUsesLichessAi()
        ? "时间控制用于与 Lichess 电脑的对局（需选择限时控制，通讯棋不限时不适用）。"
        : "选择进行中的 Lichess 对局时以该局时间为准；发起的不限时挑战不设棋钟。"
      : "";
    return `
      ${modeTabs}
      ${this.sourceSelectFieldHtml()}
      ${missingStockfish}
      ${this.setupColorFieldHtml()}
      ${opponentHtml}
      ${this.timeControlFieldHtml(timeNote)}
      ${this.startButtonHtml()}
    `;
  }

  private sandboxSetupHtml(options: ChessOptions): string {
    let opponentHtml = "";
    if (this.setup.external) {
      opponentHtml = `
        <div class="field">
          <label>对手棋力</label>
          <div class="readonly-value">人类对手（Lichess 外部对弈）</div>
          <div class="muted small">沙盒模式下使用 Lichess 对局时，另一方只能是人类玩家，不允许机器与 Lichess 对战；可发起不限时挑战或附着进行中的 Lichess 对局。</div>
        </div>
        ${this.lichessHumanChallengeHtml()}
        ${this.lichessGamesListHtml()}
      `;
    } else {
      const opponentColor = otherColor(this.setup.color);
      const side = this.setup.sandbox[opponentColor];
      const engineOptions: CSelectOption[] = [
        { value: "human", label: "人类玩家", short: "人类玩家" },
        ...options.engines.map((engine) => ({
          value: engine.id,
          label: `${engine.name} · ${engine.kind === "builtin" ? "内置" : "UCI"} · ${
            engine.rating
          }${engine.available ? "" : "（不可用）"}`,
          disabled: !engine.available,
        })),
      ];
      let strength = "";
      if (side.sideId !== "human") {
        const record = this.engineById(side.sideId);
        const isUci = record?.kind === "uci";
        strength = `
          <div class="strength-box">
            ${
              isUci
                ? `<div class="field compact">
                    <label>目标等级分（UCI_Elo）</label>
                    <input type="number" min="400" max="3500" step="10" value="${escapeHtml(
                      side.targetElo,
                    )}" placeholder="留空 = 满棋力" data-field="sandbox-target-elo" data-color="${opponentColor}" />
                  </div>`
                : ""
            }
            <div class="field compact">
              <label>每步限时（秒）</label>
              <input type="number" min="0.05" max="30" step="0.05" value="${
                side.timeLimit
              }" data-field="sandbox-time" data-color="${opponentColor}" />
            </div>
            <div class="field compact">
              <label>搜索深度（0 = 自动）</label>
              <input type="number" min="0" max="30" step="1" value="${
                side.depth
              }" data-field="sandbox-depth" data-color="${opponentColor}" />
            </div>
            ${
              isUci
                ? `<div class="field compact">
                    <label>Skill Level <span id="skill-value-${opponentColor}">${
                      side.skill
                    }</span></label>
                    <input type="range" min="0" max="20" step="1" value="${
                      side.skill
                    }" data-field="sandbox-skill" data-color="${opponentColor}" />
                  </div>`
                : `<div class="muted small">内置引擎无需 UCI 参数，深度影响棋力。</div>`
            }
          </div>
        `;
      }
      opponentHtml = `
        <div class="field">
          <label>对手棋力</label>
          ${cselectHtml("sandbox-opponent", side.sideId, engineOptions)}
          ${strength}
        </div>
      `;
    }
    const timeNote = this.setup.external
      ? "选择进行中的 Lichess 对局时以该局时间为准；发起的不限时挑战不设棋钟。"
      : "";
    return `
      ${this.sourceSelectFieldHtml()}
      ${
        this.setup.external
          ? ""
          : `<div class="muted small">自由选择执棋与对手（人类 / 内置引擎 / 自定义 UCI 引擎），对局中可提示、可分析；点击“开始下一局”返回本页重新选择参数。</div>`
      }
      ${this.setupColorFieldHtml()}
      ${opponentHtml}
      ${this.timeControlFieldHtml(timeNote)}
      ${
        this.setup.external
          ? ""
          : `<details class="advanced-details">
              <summary>高级选项：初始局面 FEN（可选）</summary>
              <div class="field">
                <label for="sandbox-fen">初始局面 FEN</label>
                <input id="sandbox-fen" type="text" value="${escapeHtml(
                  this.setup.sandbox.startFen,
                )}" placeholder="留空使用标准初始局面" data-field="start-fen" />
              </div>
            </details>`
      }
      ${this.startButtonHtml()}
    `;
  }

  // --------------------------------------------------------- general settings
  private renderGeneralSettings(): void {
    this.screen = "general-settings";
    this.screenRoot.innerHTML = `
      <div class="page-shell">
        <header class="page-header">
          <div class="page-brand">
            <span class="brand-mark small-mark">⚙</span>
            <div>
              <h2>通用设置</h2>
              <div class="subtitle">应用界面与通用偏好</div>
            </div>
          </div>
          <div class="header-actions">
            <button type="button" class="secondary small" data-app-action="back-title">返回标题界面</button>
          </div>
        </header>
        <main class="settings-page">
          <section class="panel">
            <div class="panel-head"><h2>界面</h2></div>
            <div class="field">
              <label>界面大小</label>
              ${cselectHtml(
                "general-ui-scale",
                String(this.uiScale),
                UI_SCALE_OPTIONS.map((scale) => ({
                  value: String(scale),
                  label: `${scale}%${scale === DEFAULT_UI_SCALE ? "（默认）" : ""}`,
                  short: `${scale}%`,
                })),
              )}
              <div class="muted small">当前 <b id="ui-scale-current">${this.uiScale}%</b>；调整整个界面的缩放比例，立即生效并保存到数据目录。</div>
            </div>
          </section>
          <section class="panel">
            <div class="panel-head"><h2>软件更新</h2></div>
            <label class="checkbox-row">
              <input type="checkbox" id="settings-auto-update" ${
                this.autoCheckUpdate ? "checked" : ""
              } /> 启动后自动检查更新（发现新版本时提示）
            </label>
            <div class="inline-row">
              <button type="button" class="small" data-app-action="update-check" ${
                this.updateBusy ? "disabled" : ""
              }>${this.updateBusy ? "处理中…" : "检查更新"}</button>
              ${
                this.updateAvailableVersion
                  ? `<button type="button" class="primary small" data-app-action="update-install" ${
                      this.updateBusy ? "disabled" : ""
                    }>安装 ${escapeHtml(this.updateAvailableVersion)}</button>`
                  : ""
              }
            </div>
            ${
              this.updateMessage
                ? `<div class="muted small" id="update-message">${escapeHtml(this.updateMessage)}</div>`
                : ""
            }
            ${
              this.updateRestartRequired
                ? `<div class="notice warning">更新已安装，请退出并重新启动应用以生效。</div>`
                : ""
            }
            <p class="hint">更新会下载到临时目录，安装到非活动固件分区，并在下次启动时校验、测试和切换；修改过的分区需要确认覆盖。</p>
          </section>
        </main>
      </div>
    `;
  }

  // ---------------------------------------------------------------- settings
  private renderSettings(): void {
    this.screen = "settings";
    const options = this.options;
    const showAnnotations = (() => {
      try {
        return window.localStorage.getItem("mss.showAnnotations") !== "0";
      } catch {
        return true;
      }
    })();
    if (!options) {
      this.screenRoot.innerHTML = `
        <div class="page-shell">
          <header class="page-header">
            <div class="page-brand"><h2>设置</h2></div>
            <div class="header-actions">
              <button type="button" class="secondary small" data-app-action="back-select">返回选择页</button>
              <button type="button" class="secondary small" data-app-action="back-title">返回标题界面</button>
            </div>
          </header>
          <div class="panel"><div class="muted">加载设置中…</div></div>
        </div>
      `;
      return;
    }
    const sandboxActive = this.setupMode === "sandbox";
    const rows = options.engines.map((engine) => this.engineRowHtml(engine, sandboxActive)).join("");
    const stockfishMissing = !options.stockfish.available
      ? `<div class="notice warning">
           <div>内置 Stockfish ${escapeHtml(options.stockfish.version)} 不可用，请点击安装或添加自定义引擎。</div>
           <button type="button" class="small" data-app-action="install-stockfish" ${
             this.installBusy ? "disabled" : ""
           }>${this.installBusy ? "下载中…" : "下载 Stockfish 19"}</button>
         </div>`
      : `<div class="muted small">内置引擎：Stockfish ${escapeHtml(options.stockfish.version)}（${
          options.stockfish.bundled ? "随程序提供" : "已检测到本地二进制"
        }）</div>`;
    this.screenRoot.innerHTML = `
      <div class="page-shell">
        <header class="page-header">
          <div class="page-brand">
            <span class="brand-mark small-mark">⚙</span>
            <div>
              <h2>设置</h2>
              <div class="subtitle">引擎管理与棋盘显示</div>
            </div>
          </div>
          <div class="header-actions">
            <button type="button" class="secondary small" data-app-action="back-select">返回选择页</button>
            <button type="button" class="secondary small" data-app-action="back-title">返回标题界面</button>
          </div>
        </header>
        <main class="settings-page">
          <section class="panel">
            <div class="panel-head">
              <h2>引擎管理</h2>
              <span class="muted small">${options.engines.length} 个引擎</span>
            </div>
            ${stockfishMissing}
            <div class="engine-list">${rows}</div>
            <div class="engine-add">
              <h3 class="subhead">添加自定义 UCI 引擎</h3>
              <input id="engine-name" type="text" placeholder="名称（例如 MyEngine）" />
              <input id="engine-path" type="text" placeholder="可执行文件路径" />
              <div class="inline-row">
                <input id="engine-rating" type="number" min="100" max="4000" step="10" value="1500" />
                <button type="button" data-app-action="engine-add">添加引擎</button>
              </div>
            </div>
            <p class="hint">
              自定义引擎的参考等级分由你提供；可点击“对战校准并保存”，让该引擎与已知棋力的
              Stockfish（按不同 UCI_Elo 基准）及内置引擎进行若干盘快棋，根据战绩估算并保存参考等级分。
              内置 Stockfish 可在沙盒模式的“引擎棋力校对”面板中快速调节目标等级分。
            </p>
          </section>
          <section class="panel">
            <div class="panel-head"><h2>棋盘显示</h2></div>
            <div class="field">
              <label>着子动画</label>
              ${cselectHtml(
                "settings-move-animation",
                String(this.moveAnimationMs),
                MOVE_ANIMATION_OPTIONS.map((option) => ({
                  value: String(option.value),
                  label: option.label,
                  short: option.short,
                })),
              )}
              <div class="muted small">当前 <b id="move-animation-current">${escapeHtml(
                moveAnimationShort(this.moveAnimationMs),
              )}</b>；控制棋盘走子动画时长，选择“关闭”可禁用动画。</div>
            </div>
            <label class="checkbox-row">
              <input type="checkbox" id="settings-show-annotations" ${
                showAnnotations ? "checked" : ""
              } /> 默认显示棋盘着法评注与标注
            </label>
            <label class="checkbox-row">
              <input type="checkbox" id="settings-board-sound" ${
                this.boardSoundEnabled ? "checked" : ""
              } /> 棋盘音效（走子、吃子、将军、对局结束）
            </label>
            <label class="checkbox-row">
              <input type="checkbox" id="settings-move-announce" ${
                this.moveAnnounceEnabled ? "checked" : ""
              } /> 着法语音播报
            </label>
            <p class="hint">生涯模式对局进行中不会显示引擎分析与评注；对局结束后可在棋局页查看。音效与播报为全局棋盘设置（棋局、谜题等页面生效），可随时关闭。</p>
          </section>
          <section class="panel">
            <div class="panel-head"><h2>对弈操作</h2></div>
            <label class="checkbox-row">
              <input type="checkbox" id="settings-auto-confirm" ${
                this.autoConfirmMove ? "checked" : ""
              } /> 着子后自动确认（无需点击“确认”按钮）
            </label>
            <p class="hint">关闭时，走子后棋钟继续计时，需点击棋钟旁的“确认”按钮才完成着子并停钟；确认前可点击“撤销”恢复该步且不计入悔棋。通讯棋没有棋钟，但同样显示确认/撤销按钮。开启此项后走子立即完成。</p>
          </section>
          <section class="panel">
            <div class="panel-head">
              <h2>Lichess 适配（可选）</h2>
              <span class="badge ${this.lichessValid ? "accent" : ""}">${
                this.lichessValid
                  ? `已验证${this.lichessAccount?.username ? ` · ${escapeHtml(this.lichessAccount.username)}` : ""}`
                  : this.lichessToken
                    ? "未验证 / 无效"
                    : "未配置"
              }</span>
            </div>
            <div class="field">
              <label for="settings-lichess-token">Lichess API Token</label>
              <input
                id="settings-lichess-token"
                type="password"
                autocomplete="off"
                value="${escapeHtml(this.lichessToken)}"
                placeholder="在 lichess.org/account/oauth/token 创建并粘贴 Token"
              />
              <div class="muted small">Token 保存在 data/settings.json；仅当通过 Lichess API 验证后才可使用谜题页与生涯/沙盒模式中的 Lichess 外部对弈。</div>
            </div>
            <div class="inline-row">
              <button type="button" class="primary small" data-app-action="lichess-save-token" ${
                this.lichessTokenBusy ? "disabled" : ""
              }>${this.lichessTokenBusy ? "验证中…" : "保存并验证"}</button>
              <button type="button" class="secondary small" data-app-action="lichess-clear-token" ${
                this.lichessTokenBusy ? "disabled" : ""
              }>清除 Token</button>
            </div>
            ${
              this.lichessError
                ? `<div class="notice warning">${escapeHtml(this.lichessError)}</div>`
                : ""
            }
            ${
              this.lichessValid && this.lichessAccount
                ? `<div class="info-box compact">已连接 Lichess 账号 <b>${escapeHtml(
                    this.lichessAccount.username,
                  )}</b>${
                    this.lichessAccount.ratings &&
                    Object.keys(this.lichessAccount.ratings).length > 0
                      ? ` · ${Object.entries(this.lichessAccount.ratings)
                          .map(([key, value]) => `${escapeHtml(key)} ${value}`)
                          .join(" · ")}`
                      : ""
                  }</div>`
                : ""
            }
            <p class="hint">通过 Lichess Board API 在排位/休闲/自由模式中附着进行中的 Lichess 对局或与电脑开始对局（走子、认输、和棋与状态流同步）；生涯排位按等级分自动匹配 Lichess AI 等级并计入等级分与统计，休闲对局计入最近对局统计；谜题作为设置前的独立页面提供每日/随机谜题。Token 无效或未验证时功能保持禁用。</p>
          </section>
        </main>
      </div>
    `;
  }

  private engineRowHtml(engine: EngineRecord, sandboxActive: boolean): string {
    const isCustom = engine.kind === "uci" && !engine.builtin_default;
    const canMeasure = sandboxActive && engine.kind === "uci" && !engine.builtin_default;
    const measuring = this.measureBusy === engine.id;
    const measureDisabled = measuring || !engine.available;
    return `
      <div class="engine-row ${engine.available ? "" : "unavailable"}">
        <div class="engine-main">
          <strong>${escapeHtml(engine.name)}</strong>
          <span class="badge">${engine.kind === "builtin" ? "内置" : "UCI"}</span>
          <span class="availability ${engine.available ? "ok" : "bad"}">${
            engine.available ? "可用" : "不可用"
          }</span>
        </div>
        <div class="engine-sub">
          <span>参考等级分 <b>${engine.rating}</b></span>
          ${
            isCustom
              ? `<input type="number" class="mini-input" min="100" max="4000" step="10" value="${engine.rating}" data-engine-rating="${escapeHtml(engine.id)}" />
                 <button type="button" class="small" data-app-action="engine-save" data-engine-id="${escapeHtml(engine.id)}">保存</button>`
              : ""
          }
          ${
            canMeasure || (engine.kind === "uci" && !engine.builtin_default)
              ? `<button type="button" class="small" data-app-action="engine-measure" data-engine-id="${escapeHtml(
                  engine.id,
                )}" ${measureDisabled ? "disabled" : ""}>${measuring ? "校准中…" : "对战校准并保存"}</button>`
              : ""
          }
          ${
            isCustom
              ? `<button type="button" class="small danger" data-app-action="engine-remove" data-engine-id="${escapeHtml(engine.id)}">删除</button>`
              : ""
          }
        </div>
      </div>
    `;
  }

  private async addEngine(): Promise<void> {
    const nameEl = this.root.querySelector<HTMLInputElement>("#engine-name");
    const pathEl = this.root.querySelector<HTMLInputElement>("#engine-path");
    const ratingEl = this.root.querySelector<HTMLInputElement>("#engine-rating");
    if (!nameEl || !pathEl || !ratingEl) return;
    const name = nameEl.value.trim();
    const path = pathEl.value.trim();
    const rating = Number(ratingEl.value || 1500);
    if (!name || !path) {
      this.toast("请填写引擎名称和可执行文件路径", "error");
      return;
    }
    try {
      await chessProfile({ op: "add_engine", name, path, rating });
      await this.refreshOptions(false);
      this.toast(`已添加引擎：${name}`, "info");
    } catch (error) {
      this.toast(`添加引擎失败：${(error as Error).message}`, "error");
    }
  }

  private async saveEngineRating(engineId: string): Promise<void> {
    const input = this.root.querySelector<HTMLInputElement>(
      `[data-engine-rating="${CSS.escape(engineId)}"]`,
    );
    if (!input) return;
    const rating = Number(input.value);
    if (!Number.isFinite(rating)) {
      this.toast("等级分必须是数字", "error");
      return;
    }
    try {
      await chessProfile({ op: "update_engine", id: engineId, rating });
      await this.refreshOptions(false);
      this.toast("参考等级分已更新", "info");
    } catch (error) {
      this.toast(`更新失败：${(error as Error).message}`, "error");
    }
  }

  private async measureEngine(engineId: string): Promise<void> {
    if (this.measureBusy) return;
    this.measureBusy = engineId;
    this.renderSettings();
    try {
      const response: ProfileResponse = await chessProfile({
        op: "measure_engine",
        id: engineId,
        store: true,
      });
      const measurement = response.measurement;
      if (measurement) {
        if (measurement.method === "builtin") {
          this.toast(`内置引擎参考等级分 ${measurement.rating}`, "info");
        } else {
          const games = measurement.games ?? 0;
          const record =
            games > 0
              ? `（${games} 局：${measurement.wins ?? 0} 胜 ${measurement.draws ?? 0} 和 ${
                  measurement.losses ?? 0
                } 负）`
              : "";
          this.toast(
            `对战校准完成：等级分 ${measurement.rating}${record}，已保存`,
            "info",
          );
        }
      }
      await this.refreshOptions(false);
    } catch (error) {
      this.toast(`测定失败：${(error as Error).message}`, "error");
      await this.refreshOptions(false).catch(() => undefined);
    } finally {
      this.measureBusy = null;
      this.renderSettings();
    }
  }

  private async removeEngine(engineId: string): Promise<void> {
    if (!window.confirm("确定要删除这个自定义引擎吗？")) return;
    try {
      await chessProfile({ op: "remove_engine", id: engineId });
      await this.refreshOptions(false);
      this.toast("已删除自定义引擎", "info");
    } catch (error) {
      this.toast(`删除失败：${(error as Error).message}`, "error");
    }
  }

  private async resetCareer(): Promise<void> {
    try {
      await chessProfile({ op: "reset_career" });
      this.casualTouched = false;
      await this.refreshOptions(false);
      this.toast("生涯数据已重置", "info");
    } catch (error) {
      this.toast(`重置失败：${(error as Error).message}`, "error");
    }
  }

  private async resetPuzzleStats(): Promise<void> {
    this.disarmPuzzleStatsReset();
    try {
      const result = await lichessProfile({ op: "reset_puzzle_stats" });
      if (result.stats && typeof result.stats === "object") {
        this.puzzleStats = result.stats as PuzzleStats;
      }
      if (this.screen === "select") this.renderSelect();
      else if (this.screen === "lichess-puzzles") this.renderLichessPuzzles();
      this.toast("谜题统计已重置", "info");
    } catch (error) {
      this.toast(`重置失败：${(error as Error).message}`, "error");
    }
  }

  private disarmPuzzleStatsReset(): void {
    this.puzzleStatsResetArmed = false;
    if (this.puzzleStatsResetTimer !== null) {
      window.clearTimeout(this.puzzleStatsResetTimer);
      this.puzzleStatsResetTimer = null;
    }
  }

  private armPuzzleStatsReset(): void {
    this.puzzleStatsResetArmed = true;
    if (this.puzzleStatsResetTimer !== null) {
      window.clearTimeout(this.puzzleStatsResetTimer);
    }
    this.puzzleStatsResetTimer = window.setTimeout(() => {
      this.disarmPuzzleStatsReset();
      if (this.screen === "select") this.renderSelect();
    }, 6000);
  }

  private async loadPuzzleStats(): Promise<void> {
    if (this.puzzleStatsLoading) return;
    this.puzzleStatsLoading = true;
    try {
      const result = await lichessProfile({ op: "lichess_puzzle_stats" });
      if (result.stats && typeof result.stats === "object") {
        this.puzzleStats = result.stats as PuzzleStats;
        if (this.screen === "select") this.renderSelect();
      }
    } catch {
      // Puzzle stats are best-effort UI information.
    } finally {
      this.puzzleStatsLoading = false;
    }
  }

  private async installStockfish(): Promise<void> {
    if (this.installBusy) return;
    this.installBusy = true;
    this.renderSettings();
    try {
      const response = await chessProfile({ op: "install_stockfish" });
      const ok = response.ok !== false && response.stockfish?.available;
      if (ok) {
        this.toast("Stockfish 19 已就绪", "info");
      } else {
        this.toast(
          `安装失败：${response.message ?? "请检查网络或手动配置引擎路径"}`,
          "error",
        );
      }
      await this.refreshOptions(false);
    } catch (error) {
      this.toast(`安装失败：${(error as Error).message}`, "error");
      await this.refreshOptions(false).catch(() => undefined);
    } finally {
      this.installBusy = false;
      this.renderSettings();
    }
  }

  // ------------------------------------------------------------- lichess
  private async refreshLichessStatus(saveToken?: string): Promise<void> {
    if (this.lichessTokenBusy) return;
    this.lichessTokenBusy = true;
    this.lichessError = "";
    if (this.screen === "settings") this.renderSettings();
    try {
      const body: Record<string, unknown> = { op: "lichess_status" };
      if (saveToken !== undefined) body.token = saveToken;
      const result = await lichessProfile(body);
      const valid = result.valid === true;
      this.lichessValid = valid;
      this.lichessError =
        typeof result.error === "string" && result.error ? result.error : "";
      if (valid && result.account && typeof result.account === "object") {
        this.lichessAccount = result.account as LichessAccount;
        if (saveToken !== undefined) this.lichessToken = saveToken;
      } else {
        this.lichessAccount = null;
        if (saveToken === "") this.lichessToken = "";
      }
    } catch (error) {
      this.lichessValid = false;
      this.lichessAccount = null;
      this.lichessError = (error as Error).message;
    } finally {
      this.lichessTokenBusy = false;
      if (!this.lichessValid && this.setup.external) {
        this.setup.external = false;
      }
      if (this.screen === "settings") this.renderSettings();
      else if (this.screen === "select") this.renderSelect();
      else if (this.screen === "setup") {
        this.renderSetup();
        if (this.setup.external && this.lichessValid) {
          void this.refreshLichessGames();
        }
      } else if (this.screen === "lichess-puzzles") this.renderLichessPuzzles();
    }
  }

  private async saveLichessToken(): Promise<void> {
    const input = this.root.querySelector<HTMLInputElement>("#settings-lichess-token");
    const token = input?.value.trim() ?? "";
    if (!token) {
      this.toast("请输入 Lichess API Token", "error");
      return;
    }
    this.lichessToken = token;
    await this.refreshLichessStatus(token);
    if (this.lichessValid) {
      this.toast("Lichess API Token 已验证并保存", "info");
    } else {
      this.toast(`验证失败：${this.lichessError || "Token 无效"}`, "error");
    }
  }

  private async clearLichessToken(): Promise<void> {
    await this.refreshLichessStatus("");
    this.toast("已清除 Lichess API Token", "info");
  }

  private async openLichessPuzzles(): Promise<void> {
    if (!(await this.closeActiveGame(true))) return;
    this.screen = "lichess-puzzles";
    this.renderLichessPuzzles();
    if (this.lichessToken && !this.lichessValid && !this.lichessTokenBusy) {
      await this.refreshLichessStatus();
    }
  }

  private lichessPuzzleHeader(): string {
    return `
      <header class="page-header">
        <div class="page-brand">
          <span class="brand-mark small-mark">🧩</span>
          <div>
            <h2>Lichess 谜题</h2>
            <div class="subtitle">独立谜题页面 · 按难度匹配练习</div>
          </div>
        </div>
        <div class="header-actions">
          <button type="button" class="secondary small" data-app-action="open-settings">设置</button>
          <button type="button" class="secondary small" data-app-action="back-select">返回国际象棋</button>
          <button type="button" class="secondary small" data-app-action="back-title">返回标题界面</button>
        </div>
      </header>
    `;
  }

  private async refreshLichessGames(): Promise<void> {
    if (!this.lichessValid || this.lichessGamesBusy) return;
    this.lichessGamesBusy = true;
    if (this.screen === "setup") this.renderSetup();
    try {
      const result = await lichessProfile({ op: "lichess_games" });
      if (result.account && typeof result.account === "object") {
        this.lichessAccount = result.account as LichessAccount;
      }
      this.lichessGames = Array.isArray(result.games)
        ? (result.games as LichessGame[])
        : [];
      if (
        this.lichessSelectedGameId &&
        !this.lichessGames.some((game) => game.id === this.lichessSelectedGameId)
      ) {
        this.lichessSelectedGameId = null;
      }
      if (!this.lichessSelectedGameId && this.lichessGames.length > 0) {
        this.lichessSelectedGameId = this.lichessGames[0].id;
      }
    } catch (error) {
      this.toast(`读取 Lichess 对局失败：${(error as Error).message}`, "error");
    } finally {
      this.lichessGamesBusy = false;
      if (this.screen === "setup") this.renderSetup();
    }
  }

  private stopPendingChallengePolling(clearPending: boolean): void {
    if (this.lichessPendingTimer !== null) {
      window.clearInterval(this.lichessPendingTimer);
      this.lichessPendingTimer = null;
    }
    if (clearPending) {
      this.lichessPendingChallenge = null;
      this.lichessPendingStartedAt = 0;
    }
  }

  private startPendingChallengePolling(): void {
    if (this.lichessPendingTimer !== null) return;
    if (this.lichessPendingStartedAt <= 0) {
      this.lichessPendingStartedAt = Date.now();
    }
    const tick = async (): Promise<void> => {
      const pending = this.lichessPendingChallenge;
      if (!pending || !this.lichessValid) {
        this.stopPendingChallengePolling(false);
        return;
      }
      if (this.screen !== "setup") {
        // Pause while away from the setup page; renderSetup resumes polling.
        if (this.lichessPendingTimer !== null) {
          window.clearInterval(this.lichessPendingTimer);
          this.lichessPendingTimer = null;
        }
        return;
      }
      if (Date.now() - this.lichessPendingStartedAt > 180000) {
        this.stopPendingChallengePolling(true);
        if (this.screen === "setup") this.renderSetup();
        this.toast(`等待 ${pending.username} 接受挑战超时`, "warning");
        return;
      }
      try {
        const result = await lichessProfile({ op: "lichess_games" });
        if (result.account && typeof result.account === "object") {
          this.lichessAccount = result.account as LichessAccount;
        }
        const games = Array.isArray(result.games)
          ? (result.games as LichessGame[])
          : [];
        this.lichessGames = games;
        const accepted = games.find((game) => game.id === pending.id);
        if (!accepted) return;
        this.stopPendingChallengePolling(true);
        this.lichessSelectedGameId = accepted.id;
        if (this.screen !== "setup" || this.starting) return;
        this.toast(`${pending.username} 已接受挑战，正在进入对局…`, "info");
        await this.startExternalSession({ lichess_game_id: accepted.id });
      } catch {
        // Keep polling until the timeout or the user stops waiting.
      }
    };
    this.lichessPendingTimer = window.setInterval(() => {
      void tick();
    }, 3000);
  }

  private async sendLichessChallenge(): Promise<void> {
    if (this.lichessChallengeBusy || this.starting) return;
    const username = this.lichessChallengeUsername.trim();
    if (!username) {
      this.toast("请输入要挑战的 Lichess 用户名", "warning");
      return;
    }
    if (!this.lichessValid) {
      this.toast("请先在设置中配置并验证有效的 Lichess API Token", "warning");
      return;
    }
    this.lichessChallengeBusy = true;
    if (this.screen === "setup") this.renderSetup();
    try {
      const result = await lichessProfile({
        op: "lichess_challenge_user",
        username,
        color: this.lichessAiColor,
      });
      if (result.account && typeof result.account === "object") {
        this.lichessAccount = result.account as LichessAccount;
      }
      if (Array.isArray(result.games)) {
        this.lichessGames = result.games as LichessGame[];
      }
      const challenge =
        result.challenge && typeof result.challenge === "object"
          ? (result.challenge as Record<string, unknown>)
          : {};
      const id = String(challenge.id ?? "").trim();
      const rawUrl = String(challenge.url ?? "").trim();
      const url = rawUrl.startsWith("https://lichess.org/") ? rawUrl : "";
      if (!id) {
        this.toast("Lichess 未返回挑战 ID", "error");
      } else {
        this.stopPendingChallengePolling(false);
        this.lichessPendingChallenge = { id, url, username };
        this.lichessChallengeUsername = "";
        this.startPendingChallengePolling();
        this.toast(`已向 ${username} 发送不限时挑战，等待对方接受…`, "info");
      }
    } catch (error) {
      this.toast(`发起挑战失败：${(error as Error).message}`, "error");
    } finally {
      this.lichessChallengeBusy = false;
      if (this.screen === "setup") this.renderSetup();
    }
  }

  private lichessHumanChallengeHtml(): string {
    const pending = this.lichessPendingChallenge;
    const pendingHtml = pending
      ? `
        <div class="notice lichess-pending-challenge">
          <div>
            已向 <b>${escapeHtml(pending.username)}</b> 发送不限时挑战（ID
            ${escapeHtml(pending.id)}），等待对方接受…
            ${
              pending.url
                ? `<a href="${escapeHtml(pending.url)}" target="_blank" rel="noreferrer">${escapeHtml(
                    pending.url,
                  )}</a>`
                : ""
            }
          </div>
          <button type="button" class="secondary small" data-app-action="setup-lichess-cancel-challenge">停止等待</button>
        </div>
      `
      : "";
    const disabled =
      !this.lichessValid || this.starting || this.lichessChallengeBusy;
    return `
      <div class="field lichess-challenge-field">
        <label for="setup-lichess-username">向 Lichess 用户发起不限时挑战</label>
        <div class="lichess-challenge-row">
          <input
            id="setup-lichess-username"
            type="text"
            value="${escapeHtml(this.lichessChallengeUsername)}"
            placeholder="输入 Lichess 用户名"
            data-field="lichess-challenge-username"
          />
          <button type="button" class="primary small" data-app-action="setup-lichess-challenge-user" ${
            disabled ? "disabled" : ""
          }>${this.lichessChallengeBusy ? "发送中…" : "发起不限时挑战"}</button>
        </div>
        <div class="muted small">挑战通过 Lichess 发送（通讯棋，不设棋钟）；对方接受后自动进入对局。</div>
      </div>
      ${pendingHtml}
    `;
  }

  private puzzleDifficultyOptions(): CSelectOption[] {
    const accountRating = this.lichessAccount?.ratings?.puzzle;
    const recommendedLabel = accountRating
      ? `按账号等级推荐（${accountRating}）`
      : "按账号等级推荐";
    return [
      {
        value: "recommended",
        label: recommendedLabel,
        short: accountRating ? `账号推荐 ${accountRating}` : "账号推荐",
      },
      ...PUZZLE_DIFFICULTY_PRESETS,
      { value: "custom", label: "自定义等级分", short: "自定义" },
    ];
  }

  private puzzleStatsHtml(): string {
    const stats = this.puzzleStats;
    if (!stats) {
      return `
        <section class="panel">
          <div class="panel-head">
            <h2>谜题统计</h2>
          </div>
          <div class="muted small">正在读取谜题统计…</div>
        </section>
      `;
    }
    const avg = (value: number | null) => formatAverageRating(value);
    return `
      <section class="panel puzzle-stats-panel">
        <div class="panel-head">
          <h2>谜题统计</h2>
          <div class="panel-head-actions">
            <span class="muted small">本地累计数据</span>
            <button
              type="button"
              class="link-btn${this.puzzleStatsResetArmed ? " confirm" : ""}"
              data-app-action="reset-puzzle-stats"
            >${this.puzzleStatsResetArmed ? "再次点击确认重置" : "重置谜题统计"}</button>
          </div>
        </div>
        <div class="puzzle-stats-grid">
          <div class="puzzle-stat-card">
            <span>成功着法总数</span>
            <b>${stats.successful_moves}</b>
          </div>
          <div class="puzzle-stat-card">
            <span>失败着法总数</span>
            <b>${stats.failed_moves}</b>
          </div>
          <div class="puzzle-stat-card wide">
            <span>完成题数</span>
            <b>${stats.completed_count}</b>
            <em>平均难度（等级分）：${avg(stats.completed_avg_rating)}</em>
          </div>
          <div class="puzzle-stat-card wide">
            <span>成功解答数（未查看答案）</span>
            <b>${stats.solved_without_answer_count}</b>
            <em>平均难度（等级分）：${avg(stats.solved_without_answer_avg_rating)}</em>
          </div>
          <div class="puzzle-stat-card wide">
            <span>没用提示</span>
            <b>${stats.no_hint_count}</b>
            <em>平均难度（等级分）：${avg(stats.no_hint_avg_rating)}</em>
          </div>
          <div class="puzzle-stat-card wide">
            <span>没有错着</span>
            <b>${stats.no_wrong_count}</b>
            <em>平均难度（等级分）：${avg(stats.no_wrong_avg_rating)}</em>
          </div>
          <div class="puzzle-stat-card wide">
            <span>完美解答（不使用提示，没有错着）</span>
            <b>${stats.perfect_count}</b>
            <em>平均难度（等级分）：${avg(stats.perfect_avg_rating)}</em>
          </div>
          <div class="puzzle-stat-card wide">
            <span>使用提示次数 / 查看答案次数 / 跳过次数</span>
            <b>${stats.hints_used} / ${stats.answers_viewed} / ${stats.skipped_count}</b>
            <em>跳过：未完成题目就加载下一题</em>
          </div>
        </div>
      </section>
    `;
  }

  private renderLichessPuzzles(): void {
    const puzzle = this.lichessPuzzle;
    const busy = this.lichessPuzzleBusy || !this.lichessValid;
    let body = `<div class="muted">选择难度后点击“获取谜题”开始练习。</div>`;
    if (!this.lichessValid) {
      body = `
        <div class="notice warning">
          <div>Lichess 谜题需要通过 Lichess API 验证的有效 Token；请先在设置中配置并保存 Token。</div>
          <button type="button" class="small" data-app-action="open-settings">前往设置</button>
        </div>
      `;
    } else if (puzzle) {
      const themes =
        puzzle.themes.length > 0
          ? puzzle.themes.map((theme) => escapeHtml(theme)).join(" · ")
          : "—";
      const checkText = puzzle.check ? " · 将军!" : "";
      const hint = this.lichessPuzzleHint;
      const hintBusy = this.lichessPuzzleHintBusy || busy;
      const pieceName =
        hint?.piece
          ? PIECE_NAMES[hint.piece.toUpperCase()] ?? hint.piece
          : "";
      const hintColor = hint?.color ? sideLabel(hint.color) : sideLabel(puzzle.turn);
      let hintText = "";
      if (hint && hint.stage === "piece" && hint.from) {
        hintText = `提示：移动 ${escapeHtml(hintColor)}${escapeHtml(pieceName)}（${escapeHtml(hint.from)}）`;
      } else if (hint && hint.stage === "solution") {
        const line = (hint.line ?? []).map((item) => escapeHtml(item)).join(" ");
        const coordinates =
          hint.from && hint.to ? `（${escapeHtml(hint.from)}→${escapeHtml(hint.to)}）` : "";
        hintText = `解答：${line || escapeHtml(hint.san ?? "")}${coordinates}`;
      }
      const hintButtons = puzzle.solved
        ? ""
        : !hint
          ? `<button type="button" class="secondary small" data-app-action="lichess-puzzle-hint" ${
              hintBusy ? "disabled" : ""
            }>${this.lichessPuzzleHintBusy ? "提示中…" : "提示"}</button>`
          : hint.stage === "piece"
            ? `<button type="button" class="primary small" data-app-action="lichess-puzzle-solution" ${
                hintBusy ? "disabled" : ""
              }>${this.lichessPuzzleHintBusy ? "载入解答中…" : "查看解答"}</button>`
            : "";
      body = `
        <div class="lichess-puzzle-meta">
          <span class="badge accent">谜题 ${escapeHtml(puzzle.id)}</span>
          <span class="muted small">难度 ${puzzle.rating ?? "—"}${
            puzzle.plays ? ` · 已有 ${puzzle.plays} 次尝试` : ""
          }</span>
          <span class="badge">${puzzle.solved ? "已完成" : `进度 ${puzzle.index}/${puzzle.solution_length}`}</span>
        </div>
        <div id="lichess-puzzle-board" class="board lichess-board"></div>
        <div class="status-row">
          <div class="game-status">${
            puzzle.solved
              ? "谜题已完成！点击“下一题”继续"
              : `你的回合（${escapeHtml(sideLabel(puzzle.turn))}）${checkText} · 在棋盘上走出答案`
          }</div>
          <div class="status-actions">${hintButtons}</div>
        </div>
        ${
          hintText
            ? `<div class="notice puzzle-hint-notice">${hintText}</div>`
            : ""
        }
        ${
          puzzle.message
            ? `<div class="notice ${puzzle.wrong ? "warning" : ""}">${escapeHtml(
                puzzle.message,
              )}</div>`
            : ""
        }
        ${puzzle.wrong ? `<div class="muted small">提示：${escapeHtml(themes)}</div>` : ""}
        <div class="muted small">主题：${themes}</div>
      `;
    }
    const customRatingHtml =
      this.lichessPuzzleDifficulty === "custom"
        ? `
          <div class="field compact puzzle-custom-rating-field">
            <label for="puzzle-custom-rating">自定义目标等级分</label>
            <input
              id="puzzle-custom-rating"
              type="number"
              min="400"
              max="3500"
              step="10"
              value="${Number.isFinite(this.lichessPuzzleCustomRating) ? this.lichessPuzzleCustomRating : 1500}"
            />
            <div class="muted small">Lichess 仅提供预设难度档位，自定义等级分会按账号谜题等级分换算到最接近的档位。</div>
          </div>
        `
        : "";
    const actionLabel = this.lichessPuzzleBusy
      ? "加载中…"
      : puzzle
        ? "下一题"
        : "获取谜题";
    this.screenRoot.innerHTML = `
      <div class="page-shell">
        ${this.lichessPuzzleHeader()}
        <main class="settings-page">
          <section class="panel">
            <div class="panel-head">
              <h2>谜题</h2>
              <span class="muted small">按难度匹配的 Lichess 谜题</span>
            </div>
            <div class="puzzle-toolbar">
              <div class="field compact puzzle-difficulty-field">
                <label>难度</label>
                ${cselectHtml(
                  "puzzle-difficulty",
                  this.lichessPuzzleDifficulty,
                  this.puzzleDifficultyOptions(),
                )}
              </div>
              ${customRatingHtml}
              <button type="button" class="primary" data-app-action="lichess-puzzle" ${
                busy ? "disabled" : ""
              }>${actionLabel}</button>
            </div>
            ${body}
          </section>
        </main>
      </div>
    `;
    if (puzzle) {
      const container = this.root.querySelector<HTMLElement>("#lichess-puzzle-board");
      if (container) {
        const pieces =
          puzzle.pieces && puzzle.pieces.length > 0
            ? puzzle.pieces
            : piecesFromFen(puzzle.fen);
        const kings = kingsFromPieces(pieces);
        const checkSquare =
          puzzle.check && kings[puzzle.turn] ? kings[puzzle.turn] : null;
        const captureSquare =
          puzzle.last_capture && puzzle.last_move ? puzzle.last_move.to : null;
        const hint = this.lichessPuzzleHint;
        const hintSquare =
          hint && !puzzle.solved && hint.from ? hint.from : null;
        const view: BoardView = {
          pieces,
          flipped: (puzzle.solver_color ?? puzzle.turn) === "black",
          selected: this.lichessPuzzleSelected,
          legal: puzzle.solved ? [] : puzzle.legal,
          lastMove: puzzle.last_move,
          hint: null,
          hintSquare,
          replayArrow: null,
          captureSquare,
          checkSquare,
          annotation: null,
          outcomeBadges: [],
          animation: null,
          interactive: !puzzle.solved && !this.lichessPuzzleBusy,
        };
        renderBoard(container, view);
      }
    }
  }

  private async loadLichessPuzzle(): Promise<void> {
    if (this.lichessPuzzleBusy) return;
    if (!this.lichessValid) {
      this.toast("请先在设置中配置并验证有效的 Lichess API Token", "warning");
      return;
    }
    // Explicit user-initiated load: drop the previous puzzle view right away
    // so a late/stale snapshot can never keep the old (e.g. solved, locked)
    // board on screen and block moves.
    this.lichessPuzzle = null;
    this.lichessPuzzleBusy = true;
    this.lichessPuzzleSelected = null;
    this.lichessPuzzleHint = null;
    this.lichessPuzzleHintBusy = false;
    if (this.screen === "lichess-puzzles") this.renderLichessPuzzles();
    try {
      const payload: Record<string, unknown> = {
        op: "lichess_puzzle",
        mode: "next",
        difficulty: this.lichessPuzzleDifficulty,
      };
      if (this.lichessPuzzleDifficulty === "custom") {
        payload.custom_rating = this.lichessPuzzleCustomRating;
      }
      const result = await lichessProfile(payload);
      if (result.stats && typeof result.stats === "object") {
        this.puzzleStats = result.stats as PuzzleStats;
        if (this.screen === "select") this.renderSelect();
      }
      if (result.puzzle && typeof result.puzzle === "object") {
        this.lichessPuzzle = result.puzzle as LichessPuzzle;
        this.lichessPuzzleSelected = null;
        this.lichessPuzzleHint = null;
        if (this.boardSoundEnabled) playBoardSound("start", true);
        if (this.moveAnnounceEnabled) {
          announceBoardMove(
            `加载谜题，${sideLabel(this.lichessPuzzle.turn)}行棋`,
            true,
          );
        }
      }
    } catch (error) {
      this.toast(`加载 Lichess 谜题失败：${(error as Error).message}`, "error");
    } finally {
      this.lichessPuzzleBusy = false;
      if (this.screen === "lichess-puzzles") this.renderLichessPuzzles();
    }
  }

  private async playLichessPuzzleMove(
    puzzle: LichessPuzzle,
    uci: string,
  ): Promise<void> {
    this.lichessPuzzleBusy = true;
    this.lichessPuzzleSelected = null;
    if (this.screen === "lichess-puzzles") this.renderLichessPuzzles();
    try {
      const result = await lichessProfile({
        op: "lichess_puzzle_move",
        id: puzzle.id,
        move: uci,
      });
      if (result.stats && typeof result.stats === "object") {
        this.puzzleStats = result.stats as PuzzleStats;
        if (this.screen === "select") this.renderSelect();
      }
      if (result.puzzle && typeof result.puzzle === "object") {
        const next = result.puzzle as LichessPuzzle;
        // Ignore a late response that belongs to a puzzle we already left.
        if (next.id !== puzzle.id || next.id !== this.lichessPuzzle?.id) {
          return;
        }
        this.lichessPuzzle = next;
        const progressed =
          next.id !== puzzle.id ||
          Number(next.index ?? 0) > Number(puzzle.index ?? 0);
        if (progressed && !next.wrong) {
          this.lichessPuzzleHint = null;
          const sound = next.solved
            ? "end"
            : next.last_check
              ? "check"
              : next.last_capture
                ? "capture"
                : "move";
          playBoardSound(sound, this.boardSoundEnabled);
          if (this.moveAnnounceEnabled) {
            const moveText = next.last_move
              ? spokenMoveAnnouncement({
                  color: next.last_color ?? otherColor(next.turn),
                  piece: next.last_piece,
                  from: next.last_move.from,
                  to: next.last_move.to,
                  capture: next.last_capture,
                  check: next.last_check,
                })
              : "";
            announceBoardMove(
              moveText ? `回答正确，${moveText}` : "回答正确",
              true,
            );
          }
        }
      }
    } catch (error) {
      this.toast(`提交谜题着法失败：${(error as Error).message}`, "error");
    } finally {
      this.lichessPuzzleBusy = false;
      if (this.screen === "lichess-puzzles") this.renderLichessPuzzles();
    }
  }

  private async requestLichessPuzzleHint(
    stage: "piece" | "solution",
  ): Promise<void> {
    const puzzle = this.lichessPuzzle;
    if (!puzzle || puzzle.solved || this.lichessPuzzleHintBusy) return;
    this.lichessPuzzleHintBusy = true;
    if (this.screen === "lichess-puzzles") this.renderLichessPuzzles();
    try {
      const result = await lichessProfile({
        op: "lichess_puzzle_hint",
        stage,
      });
      if (result.stats && typeof result.stats === "object") {
        this.puzzleStats = result.stats as PuzzleStats;
      }
      if (result.hint && typeof result.hint === "object") {
        this.lichessPuzzleHint = result.hint as LichessPuzzleHint;
      }
    } catch (error) {
      this.toast(`获取谜题提示失败：${(error as Error).message}`, "error");
    } finally {
      this.lichessPuzzleHintBusy = false;
      if (this.screen === "lichess-puzzles") this.renderLichessPuzzles();
    }
  }

  private handleBoardSquareClick(square: string): void {
    if (!square) return;
    if (this.screen === "lichess-puzzles") {
      void this.handleLichessPuzzleSquare(square);
    }
  }

  private async handleLichessPuzzleSquare(square: string): Promise<void> {
    const puzzle = this.lichessPuzzle;
    if (!puzzle || puzzle.solved || this.lichessPuzzleBusy) return;
    if (this.lichessPuzzleSelected === square) {
      this.lichessPuzzleSelected = null;
      this.renderLichessPuzzles();
      return;
    }
    if (this.lichessPuzzleSelected) {
      const candidates = puzzle.legal.filter(
        (move) => move.from === this.lichessPuzzleSelected && move.to === square,
      );
      if (candidates.length > 0) {
        const move = candidates.find((item) => item.promotion === "q") ?? candidates[0];
        await this.playLichessPuzzleMove(puzzle, move.uci);
        return;
      }
    }
    if (puzzle.legal.some((move) => move.from === square)) {
      this.lichessPuzzleSelected = square;
    } else {
      this.lichessPuzzleSelected = null;
    }
    this.renderLichessPuzzles();
  }

  private toast(message: string, kind: "info" | "error" | "warning" = "info"): void {
    this.appToastEl.textContent = message;
    this.appToastEl.className = `toast ${kind}`;
    if (this.toastTimer !== null) {
      window.clearTimeout(this.toastTimer);
    }
    this.toastTimer = window.setTimeout(() => {
      this.appToastEl.classList.add("hidden");
      this.toastTimer = null;
    }, 3600);
  }
}

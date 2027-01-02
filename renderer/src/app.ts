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
  annotationLabel,
  escapeHtml,
  formatAverageCp,
  formatCp,
  formatSeconds,
  otherColor,
  pieceName,
  reasonLabel,
  sideLabel,
  spokenMoveAnnouncement,
  timeCategoryLabel,
  type SideColor,
} from "./format";
import {
  AVAILABLE_LANGUAGES,
  currentLocale,
  saveLocalePreference,
  setLocale,
  t,
} from "./i18n";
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
const UI_THEME_KEY = "mss.uiTheme";
type UiTheme = "system" | "light" | "dark";
const DEFAULT_UI_THEME: UiTheme = "system";

function moveAnimationOptions(): Array<{ value: number; label: string; short: string }> {
  return [
    {
      value: 0,
      label: t("settings.animationOptions.off"),
      short: t("settings.animationOptions.offShort"),
    },
    {
      value: 200,
      label: t("settings.animationOptions.fast"),
      short: t("settings.animationOptions.fastShort"),
    },
    {
      value: 400,
      label: t("settings.animationOptions.standard"),
      short: t("settings.animationOptions.standardShort"),
    },
    {
      value: 650,
      label: t("settings.animationOptions.slow"),
      short: t("settings.animationOptions.slowShort"),
    },
    {
      value: 900,
      label: t("settings.animationOptions.verySlow"),
      short: t("settings.animationOptions.verySlowShort"),
    },
  ];
}

function puzzleDifficultyPresets(): CSelectOption[] {
  return [
    {
      value: "easiest",
      label: t("puzzles.difficultyOptions.easiest"),
      short: t("puzzles.difficultyOptions.easiest"),
    },
    {
      value: "easier",
      label: t("puzzles.difficultyOptions.easier"),
      short: t("puzzles.difficultyOptions.easier"),
    },
    {
      value: "normal",
      label: t("puzzles.difficultyOptions.normal"),
      short: t("puzzles.difficultyOptions.normal"),
    },
    {
      value: "harder",
      label: t("puzzles.difficultyOptions.harder"),
      short: t("puzzles.difficultyOptions.harder"),
    },
    {
      value: "hardest",
      label: t("puzzles.difficultyOptions.hardest"),
      short: t("puzzles.difficultyOptions.hardest"),
    },
  ];
}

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
  return (
    moveAnimationOptions().find((option) => option.value === ms)?.short ??
    t("settings.animationMs", { ms })
  );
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

function resolveUiTheme(theme: UiTheme): "light" | "dark" {
  if (theme === "system") {
    try {
      return window.matchMedia("(prefers-color-scheme: dark)").matches
        ? "dark"
        : "light";
    } catch {
      return "light";
    }
  }
  return theme;
}

function applyUiTheme(theme: UiTheme): void {
  const root = document.documentElement;
  root.dataset.theme = resolveUiTheme(theme);
  root.dataset.themePreference = theme;
  try {
    window.localStorage.setItem(UI_THEME_KEY, theme);
  } catch {
    // ignore storage errors
  }
}

function loadUiTheme(): UiTheme {
  try {
    const raw = window.localStorage.getItem(UI_THEME_KEY);
    if (raw === "light" || raw === "dark" || raw === "system") return raw;
  } catch {
    // ignore storage errors
  }
  return DEFAULT_UI_THEME;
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
    .map((key) => `${pieceName(key)} ${Number(map[key] ?? 0)}`)
    .filter((part) => !part.endsWith(" 0"));
  return parts.length > 0 ? parts.join(" · ") : t("common.none");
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
    .map((key) => `${annotationLabel(key)} ${Number(map[key] ?? 0)}`)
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
  private uiTheme: UiTheme = DEFAULT_UI_THEME;
  private uiLanguage = "zh-Hans";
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
  private careerResetArmed = false;
  private careerResetTimer: number | null = null;
  private lichessAiLevel = 2;
  private lichessAiColor = "random";
  private lichessCasualOpponent: "ai" | "human" = "ai";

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
    this.uiLanguage = currentLocale();
    this.uiScale = loadUiScale();
    applyUiScale(this.uiScale);
    this.uiTheme = loadUiTheme();
    applyUiTheme(this.uiTheme);
    try {
      window
        .matchMedia("(prefers-color-scheme: dark)")
        .addEventListener("change", () => {
          if (this.uiTheme === "system") applyUiTheme("system");
        });
    } catch {
      // matchMedia can be unavailable in headless contexts.
    }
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
        if (this.moveAnnounceEnabled) announceBoardMove(t("audio.moveAnnounceEnabled"), true);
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
      const savedLanguage =
        typeof settings.ui_language === "string" ? settings.ui_language : "";
      if (AVAILABLE_LANGUAGES.some((item) => item.value === savedLanguage)) {
        await setLocale(savedLanguage);
        this.uiLanguage = currentLocale();
        saveLocalePreference(this.uiLanguage);
      }
      const savedTheme = settings.ui_theme;
      if (savedTheme === "light" || savedTheme === "dark" || savedTheme === "system") {
        this.uiTheme = savedTheme;
        applyUiTheme(this.uiTheme);
      }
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
      this.toast(t("toast.backendConnect", { error: (error as Error).message }), "error");
    }
  }

  private setUiScale(scale: number): void {
    this.uiScale = Math.max(70, Math.min(200, Math.round(scale)));
    applyUiScale(this.uiScale);
    void saveSettings({ ui_scale: this.uiScale }).catch(() => undefined);
    const current = this.root.querySelector<HTMLElement>("#ui-scale-current");
    if (current) current.textContent = `${this.uiScale}%`;
  }

  private setUiTheme(theme: UiTheme): void {
    this.uiTheme = theme === "light" || theme === "dark" ? theme : "system";
    applyUiTheme(this.uiTheme);
    void saveSettings({ ui_theme: this.uiTheme }).catch(() => undefined);
  }

  private async setUiLanguage(locale: string): Promise<void> {
    await setLocale(locale);
    this.uiLanguage = currentLocale();
    saveLocalePreference(this.uiLanguage);
    await saveSettings({ ui_language: this.uiLanguage }).catch(() => undefined);
    if (this.screen === "general-settings") this.renderGeneralSettings();
    else if (this.screen === "title") this.renderTitle();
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
          this.updateMessage = t("update.found", { version: updateStatus.latest_version });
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
    this.updateMessage = t("update.checking");
    if (this.screen === "general-settings") this.renderGeneralSettings();
    try {
      const result = await checkUpdate(true);
      if (result.error) {
        this.updateMessage = t("update.checkFailed", { error: result.error });
        this.updateAvailableVersion = null;
      } else if (result.update_available) {
        this.updateAvailableVersion = result.latest_version;
        this.updateMessage = t("update.available", {
          version: result.latest_version,
          current: result.current_version,
        });
      } else {
        this.updateAvailableVersion = null;
        this.updateMessage = t("update.latest", { version: result.current_version });
      }
    } catch (error) {
      this.updateMessage = t("update.checkFailed", { error: (error as Error).message });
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
      !window.confirm(t("update.confirmInstall", { version: target }))
    ) {
      return;
    }
    this.updateBusy = true;
    this.updateMessage = t("update.installing");
    if (this.screen === "general-settings") this.renderGeneralSettings();
    try {
      let result = await installUpdate(target, false);
      if (result.requires_confirmation) {
        if (
          !window.confirm(t("update.confirmOverwrite"))
        ) {
          this.updateMessage = t("update.cancelledOverwrite");
          return;
        }
        result = await installUpdate(target, true);
      }
      if (!result.ok) {
        this.updateMessage = t("update.failed", {
          error: result.error ?? t("update.unknownError"),
        });
        return;
      }
      this.updateRestartRequired = true;
      this.updateMessage = t("update.installedRestart");
      if (
        window.confirm(t("update.confirmRestart"))
      ) {
        await this.exitApplication();
        return;
      }
    } catch (error) {
      this.updateMessage = t("update.failed", { error: (error as Error).message });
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
    } else if (id === "general-ui-theme") {
      this.setUiTheme(value === "light" || value === "dark" ? value : "system");
    } else if (id === "general-ui-language") {
      void this.setUiLanguage(value);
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
      if (!this.careerResetArmed) {
        this.armCareerReset();
        if (this.screen === "select") this.renderSelect();
        this.toast(t("dialogs.resetCareerArm"), "warning");
      } else if (window.confirm(t("dialogs.resetCareer"))) {
        await this.resetCareer();
      } else {
        this.disarmCareerReset();
        if (this.screen === "select") this.renderSelect();
      }
    } else if (action === "reset-puzzle-stats") {
      if (!this.puzzleStatsResetArmed) {
        this.armPuzzleStatsReset();
        if (this.screen === "select") this.renderSelect();
        this.toast(t("dialogs.resetPuzzleArm"), "warning");
      } else if (window.confirm(t("dialogs.resetPuzzleConfirm"))) {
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
            <p class="title-sub">${t("app.exiting")}</p>
          </div>
        </div>
      `;
    } catch (error) {
      this.toast(t("app.exitFailed", { error: (error as Error).message }), "error");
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
        keepCareer ? t("dialogs.leaveCareer") : t("dialogs.leaveGame"),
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
      this.toast(t("toast.noActiveCareer"), "warning");
      return;
    }
    try {
      const view = await getSession(active.session_id);
      this.lastMode = "career";
      this.mountGameView(view);
    } catch (error) {
      this.toast(t("toast.resumeCareerFailed", { error: (error as Error).message }), "error");
      await this.refreshOptions(false).catch(() => undefined);
    }
  }

  private async openGame(gameId: string): Promise<void> {
    if (gameId !== "chess") {
      this.toast(t("toast.bridgeComingSoon"), "warning");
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
      return { id: "human", name: t("common.player") };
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
        player_name: t("common.player"),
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
      this.toast(t("toast.startFailed", { error: (error as Error).message }), "error");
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
            player_name: t("common.player"),
          }
        : { mode: "sandbox" };
    return { ...base, external: "lichess", ...extra };
  }

  private async startExternalSession(extra: Record<string, unknown>): Promise<void> {
    if (this.starting) return;
    if (!this.lichessValid) {
      this.toast(t("toast.tokenRequired"), "warning");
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
      this.toast(t("toast.startExternalFailed", { error: (error as Error).message }), "error");
      if (this.screen === "setup") this.renderSetup();
    } finally {
      this.starting = false;
    }
  }

  private async startExternalSelectedGame(): Promise<void> {
    const gameId = this.lichessSelectedGameId;
    if (!gameId) {
      this.toast(t("setup.selectGameFirst"), "warning");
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
    const rankedAuto =
      this.setupMode === "career" && this.setup.careerMode === "ranked";
    const challenge: Record<string, unknown> = {
      level: rankedAuto ? this.rankedLichessLevel() : this.lichessAiLevel,
      color: this.lichessAiColor,
    };
    // Correspondence / unlimited: omit the clock fields so Lichess creates
    // an unlimited game instead of a realtime one.
    if (time.time_mode === "realtime" && Number(time.clock_minutes ?? 0) > 0) {
      challenge.minutes = Number(time.clock_minutes);
      challenge.increment = Number(time.clock_increment ?? 0);
    }
    await this.startExternalSession({ lichess_challenge: challenge });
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
          <p class="title-sub">${t("title.subtitle")}</p>
          <div class="title-games">
            <button type="button" class="game-tile" data-app-action="open-game" data-game="chess" ${
              chessAvailable ? "" : "disabled"
            }>
              <span class="game-tile-icon">♞</span>
              <span class="game-tile-text">
                <strong>${t("catalog.chess")}</strong>
                <small>${escapeHtml(chess?.note ?? t("catalog.chessNote"))}</small>
              </span>
            </button>
            <button type="button" class="game-tile ${bridgeAvailable ? "" : "coming"}" data-app-action="open-game" data-game="bridge">
              <span class="game-tile-icon">♣</span>
              <span class="game-tile-text">
                <strong>${t("catalog.bridge")}</strong>
                <small>${escapeHtml(bridge?.note ?? t("catalog.bridgeNote"))}</small>
              </span>
              ${bridgeAvailable ? "" : `<span class="badge">${t("catalog.bridgeNote")}</span>`}
            </button>
          </div>
          <div class="title-actions">
            <button type="button" class="secondary" data-app-action="open-general-settings">${t("title.generalSettings")}</button>
            <button type="button" class="exit-btn secondary" data-app-action="exit">${t("common.exit")}</button>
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
              <h2>${t("catalog.chess")}</h2>
              <div class="subtitle">${t("select.subtitle")}</div>
            </div>
          </div>
          <div class="header-actions">
            <button type="button" class="secondary small" data-app-action="back-title">${t("common.backTitle")}</button>
          </div>
        </header>
        <main class="select-layout">
          <section class="select-side">
            ${active ? this.activeCareerHtml(active) : ""}
            <div class="mode-cards">
              <button type="button" class="mode-card career" data-app-action="choose-mode" data-mode="career">
                <span class="mode-icon">🏆</span>
                <span>
                  <strong>${t("select.careerTitle")}</strong>
                  <small>${t("select.careerDesc")}</small>
                </span>
              </button>
              <button type="button" class="mode-card sandbox" data-app-action="choose-mode" data-mode="sandbox">
                <span class="mode-icon">♟</span>
                <span>
                  <strong>${t("select.sandboxTitle")}</strong>
                  <small>${t("select.sandboxDesc")}</small>
                </span>
              </button>
              <button type="button" class="mode-card puzzle" data-app-action="open-lichess-puzzles">
                <span class="mode-icon">🧩</span>
                <span>
                  <strong>${t("select.puzzleTitle")}</strong>
                  <small>${t("select.puzzleDesc")}${
                    this.lichessValid
                      ? this.lichessAccount?.username
                        ? t("select.connectedUser", {
                            username: this.lichessAccount.username,
                          })
                        : t("select.connected")
                      : t("select.notConnected")
                  }</small>
                </span>
              </button>
              <button type="button" class="mode-card settings" data-app-action="open-settings">
                <span class="mode-icon">⚙</span>
                <span>
                  <strong>${t("select.settingsTitle")}</strong>
                  <small>${t("select.settingsDesc")}</small>
                </span>
              </button>
            </div>
            <div class="info-box compact">
              ${t("select.infoBar", {
                rating: career?.rating ?? "—",
                peak: career?.peak_rating ?? "—",
                streak: Math.max(0, career?.streak ?? 0),
                games: career?.games ?? 0,
              })}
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
    const modeLabel =
      active.career_mode === "ranked" ? t("common.rankedShort") : t("common.casualShort");
    const colorLabel =
      active.player_color === "white" ? t("common.playWhite") : t("common.playBlack");
    const turnLabel = active.turn === "white" ? t("format.sides.white") : t("format.sides.black");
    return `
      <div class="resume-card">
        <div class="resume-head">
          <span class="badge accent">${t("select.active.title")}</span>
          <span class="muted small">${modeLabel} · ${colorLabel}</span>
        </div>
        <div class="resume-main">
          <strong>${escapeHtml(active.opponent_name)}</strong>
          <span class="muted small">${t("select.active.moves", { moves: active.moves, turn: turnLabel })}</span>
        </div>
        <button type="button" class="primary" data-app-action="resume-career">${t("select.active.resume")}</button>
      </div>
    `;
  }

  private careerOverviewHtml(career: CareerRecord | undefined, history: HistoryEntry[]): string {
    if (!career) {
      return `<div class="panel"><div class="muted">${t("select.career.loading")}</div></div>`;
    }
    const stats = career.stats;
    const played = career.wins + career.losses + career.draws;
    const winRate = played > 0 ? Math.round((career.wins / played) * 100) : 0;
    const historyHtml =
      history.length === 0
        ? `<div class="muted">${t("select.career.noHistory")}</div>`
        : history
            .slice(0, 20)
            .map((entry) => this.historyRowHtml(entry))
            .join("");
    const recordRow = (label: string, value: string): string =>
      `<div class="stat-line"><span>${escapeHtml(label)}</span><b>${value}</b></div>`;
    const avgCp =
      stats?.avg_cp_loss !== null && stats?.avg_cp_loss !== undefined
        ? formatAverageCp(stats.avg_cp_loss)
        : t("select.career.needsAnalysis");
    return `
      <div class="panel career-panel">
        <div class="panel-head">
          <h2>${t("select.career.title")}</h2>
          <button
            type="button"
            class="link-btn${this.careerResetArmed ? " confirm" : ""}"
            data-app-action="reset-career"
          >${this.careerResetArmed ? t("select.career.resetArmed") : t("select.career.reset")}</button>
        </div>
        <div class="muted small panel-note" style="margin: -4px 0 10px">
          ${t("select.career.note")}
        </div>
        <div class="rating-card">
          <div>
            <div class="rating-label">${t("common.currentRating")}</div>
            <div class="rating-value">${career.rating}</div>
          </div>
          <div class="rating-side">
            <div>${t("select.career.peak", { value: career.peak_rating })}</div>
            <div>${t("select.career.streakBest", {
              streak: Math.max(0, career.streak),
              best: career.best_streak,
            })}</div>
          </div>
        </div>
        <div class="stat-grid five">
          <div class="stat"><span>${t("select.career.games")}</span><b>${career.games}</b></div>
          <div class="stat"><span>${t("common.win")}</span><b>${career.wins}</b></div>
          <div class="stat"><span>${t("common.draw")}</span><b>${career.draws}</b></div>
          <div class="stat"><span>${t("common.loss")}</span><b>${career.losses}</b></div>
          <div class="stat"><span>${t("select.career.winRate")}</span><b>${winRate}%</b></div>
        </div>

        <details class="career-fold" open>
          <summary class="subhead">${t("select.career.sections.results")}</summary>
          <div class="career-section">
            ${recordRow(
              t("select.career.winsByColor"),
              t("select.career.winsByColorValue", {
                wins: career.wins,
                white: stats?.wins_white ?? 0,
                black: stats?.wins_black ?? 0,
              }),
            )}
            ${recordRow(t("select.career.winReasons"), reasonBreakdown(stats?.wins_by_reason))}
            ${recordRow(t("select.career.lossReasons"), reasonBreakdown(stats?.losses_by_reason))}
            ${recordRow(t("select.career.drawReasons"), reasonBreakdown(stats?.draws_by_reason))}
          </div>
        </details>

        <details class="career-fold" open>
          <summary class="subhead">${t("select.career.sections.material")}</summary>
          <div class="career-section">
            ${recordRow(
              t("select.career.movesCount", { count: stats?.moves ?? 0 }),
              breakdownText(stats?.moves_by_piece, PIECE_ORDER),
            )}
            ${recordRow(
              t("select.career.capturesCount", { count: stats?.captures ?? 0 }),
              breakdownText(stats?.captures_by_piece, CAPTURE_ORDER),
            )}
            ${recordRow(
              t("select.career.lostCount", { count: stats?.lost_pieces ?? 0 }),
              breakdownText(stats?.lost_by_piece, CAPTURE_ORDER),
            )}
            ${recordRow(
              t("select.career.specialMoves"),
              t("select.career.specialMovesValue", {
                enPassant: stats?.en_passant ?? 0,
                kingside: stats?.castle_kingside ?? 0,
                queenside: stats?.castle_queenside ?? 0,
              }),
            )}
            ${recordRow(
              t("select.career.promotions", { count: stats?.promotions ?? 0 }),
              breakdownText(stats?.promotions_by_piece, PROMO_ORDER),
            )}
            ${recordRow(
              t("select.career.checksUndo"),
              `${stats?.checks_given ?? 0} / ${stats?.times_checked ?? 0} / ${stats?.undos ?? 0}`,
            )}
          </div>
        </details>

        <details class="career-fold" open>
          <summary class="subhead">${t("select.career.sections.annotations")}</summary>
          <div class="career-section">
            ${recordRow(t("select.career.annotationStats"), annotationBreakdown(stats?.annotations))}
          </div>
        </details>

        <details class="career-fold" open>
          <summary class="subhead">${t("select.career.sections.time")}</summary>
          <div class="career-section">
            ${recordRow(t("select.career.avgCpLoss"), escapeHtml(avgCp))}
            ${recordRow(t("select.career.avgMoveTime"), formatSeconds(stats?.avg_move_time_ms ?? null))}
            ${recordRow(t("select.career.avgGameDuration"), formatSeconds(stats?.avg_game_duration_ms ?? null))}
            ${recordRow(
              t("select.career.thinkTotal"),
              `${formatSeconds(stats?.player_think_ms ?? 0)} / ${formatSeconds(
                stats?.opponent_think_ms ?? 0,
              )}`,
            )}
            ${recordRow(
              t("select.career.halfmoveLongest"),
              `${formatSeconds(stats?.longest_move_ms ?? 0)} / ${formatSeconds(
                stats?.shortest_move_ms ?? null,
              )}`,
            )}
          </div>
        </details>

        <details class="career-fold" open>
          <summary class="subhead">${t("select.career.sections.history")}</summary>
          <div class="career-section">
            ${recordRow(
              t("select.career.bestComeback"),
              t("select.career.cpValue", {
                cp: stats?.best_comeback_cp ?? 0,
                formatted: formatCp(stats?.best_comeback_cp ?? 0),
              }),
            )}
            ${recordRow(
              t("select.career.worstBlownLead"),
              t("select.career.cpValue", {
                cp: stats?.worst_blown_lead_cp ?? 0,
                formatted: formatCp(stats?.worst_blown_lead_cp ?? 0),
              }),
            )}
            ${recordRow(
              t("select.career.maxMoveGain"),
              t("select.career.cpValue", {
                cp: stats?.max_move_gain_cp ?? 0,
                formatted: formatCp(stats?.max_move_gain_cp ?? 0),
              }),
            )}
            ${recordRow(
              t("select.career.maxMoveLoss"),
              t("select.career.cpValue", {
                cp: stats?.max_move_loss_cp ?? 0,
                formatted: formatCp(-(stats?.max_move_loss_cp ?? 0)),
              }),
            )}
          </div>
        </details>

        <details class="career-fold" open>
          <summary class="subhead">${t("select.career.recentGames")}</summary>
          <div class="history-list tall">${historyHtml}</div>
        </details>
      </div>
    `;
  }

  private historyRowHtml(entry: HistoryEntry): string {
    const modeLabel =
      entry.mode === "ranked"
        ? t("common.rankedShort")
        : entry.mode === "casual"
          ? t("common.casualShort")
          : t("common.sandbox");
    const resultLabel =
      entry.result === "win"
        ? t("common.win")
        : entry.result === "loss"
          ? t("common.loss")
          : t("common.draw");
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
          <summary>${t("select.career.gameDetails")}</summary>
          <div class="history-stats">
            <div>${t("select.career.detail.moves", {
              count: stats.moves ?? 0,
              breakdown: breakdownText(stats.moves_by_piece, PIECE_ORDER),
            })}</div>
            <div>${t("select.career.detail.captures", {
              count: stats.captures ?? 0,
              breakdown: breakdownText(stats.captures_by_piece, CAPTURE_ORDER),
              lost: stats.lost_pieces ?? 0,
            })}</div>
            <div>${t("select.career.detail.special", {
              kingside: stats.castle_kingside ?? 0,
              queenside: stats.castle_queenside ?? 0,
              enPassant: stats.en_passant ?? 0,
              promotions: stats.promotions ?? 0,
            })}</div>
            <div>${t("select.career.detail.checks", {
              checks: stats.checks_given ?? 0,
              timesChecked: stats.times_checked ?? 0,
              undos: stats.undos ?? 0,
            })}</div>
            <div>${t("select.career.detail.annotations", {
              annotations: annotationBreakdown(stats.annotations),
            })}</div>
            <div>${t("select.career.detail.timing", {
              avg:
                stats.avg_cp_loss !== null && stats.avg_cp_loss !== undefined
                  ? t("format.centipawns", { value: Number(stats.avg_cp_loss).toFixed(1) })
                  : "—",
              moveTime: formatSeconds(stats.avg_move_time_ms ?? null),
              duration: formatSeconds(stats.game_duration_ms ?? null),
            })}</div>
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
          <span class="muted small">${t("select.career.playedAs", {
            color: entry.player_color === "white" ? t("common.whiteShort") : t("common.blackShort"),
          })} · ${escapeHtml(reasonLabel(entry.reason))}</span>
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
    const mode = this.setupMode;
    let body = `<div class="muted">${t("setup.loading")}</div>`;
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
              <h2>${mode === "career" ? t("select.careerTitle") : t("setup.sandboxTitle")}</h2>
              <div class="subtitle">${t("setup.subtitle")}</div>
            </div>
          </div>
          <div class="header-actions">
            <button type="button" class="secondary small" data-app-action="back-select">${t("common.backSelect")}</button>
            <button type="button" class="secondary small" data-app-action="back-title">${t("common.backTitle")}</button>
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
      {
        value: "none",
        label: t("setup.timeCorrespondence"),
        short: t("common.unlimited"),
      },
    ];
    for (const tc of options?.time_controls ?? []) {
      list.push({
        value: tc.key,
        label: `${tc.key} · ${timeCategoryLabel(tc.category)}`,
        short: tc.key,
      });
    }
    list.push({
      value: "custom",
      label: t("setup.customTime"),
      short: t("common.custom"),
    });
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
    if (minutes <= 0) return t("setup.timeCorrespondence");
    const estimate = minutes + increment * (2 / 3);
    const category =
      estimate < 3
        ? "bullet"
        : estimate < 8
          ? "blitz"
          : estimate < 25
            ? "rapid"
            : "classical";
    return t("setup.customSummary", {
      minutes,
      increment,
      category: timeCategoryLabel(category),
      reminder: defaultReminderForTime(minutes, increment),
    });
  }

  private customTimeHtml(): string {
    const { minutes, increment } = this.customTimeValues();
    return `
      <div class="custom-time-box">
        <div class="lichess-form-grid two">
          <div class="field compact">
            <label for="custom-minutes">${t("setup.baseMinutes")}</label>
            <input id="custom-minutes" type="number" min="0" max="600" step="0.5" value="${minutes}" data-field="custom-minutes" />
          </div>
          <div class="field compact">
            <label for="custom-increment">${t("setup.incrementSeconds")}</label>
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
        <label>${t("setup.timeControl")}</label>
        ${cselectHtml("setup-time", this.setup.timeKey, this.timeSelectOptions())}
        ${this.setup.timeKey === "custom" ? this.customTimeHtml() : ""}
        ${note ? `<div class="muted small">${escapeHtml(note)}</div>` : ""}
      </div>
    `;
  }

  private sourceSelectFieldHtml(): string {
    const sourceOptions: CSelectOption[] = [
      { value: "local", label: t("setup.sourceLocal"), short: t("setup.sourceLocal") },
      {
        value: "lichess",
        label: this.lichessValid
          ? t("setup.sourceLichess")
          : t("setup.sourceLichessDisabled"),
        short: this.lichessValid
          ? t("setup.sourceLichess")
          : t("setup.sourceLichessUnavailable"),
        disabled: !this.lichessValid,
      },
    ];
    return `
      <div class="field">
        <label>${t("setup.source")}</label>
        ${cselectHtml(
          "setup-source",
          this.setup.external ? "lichess" : "local",
          sourceOptions,
        )}
        <div class="setup-source-note">
          <span class="badge ${this.lichessValid ? "accent" : ""}">${
            this.lichessValid
              ? this.lichessAccount?.username
                ? t("setup.lichessConnectedUser", {
                    username: this.lichessAccount.username,
                  })
                : t("setup.lichessConnected")
              : this.lichessTokenBusy
                ? t("setup.lichessVerifying")
                : t("setup.lichessUnverified")
          }</span>
          ${
            !this.lichessValid
              ? `<button type="button" class="small secondary" data-app-action="open-settings">${t("setup.configureToken")}</button>`
              : ""
          }
        </div>
      </div>
    `;
  }

  private setupColorFieldHtml(): string {
    const whiteOption: CSelectOption = {
      value: "white",
      label: t("setup.colorWhite"),
      short: t("common.playWhite"),
    };
    const blackOption: CSelectOption = {
      value: "black",
      label: t("setup.colorBlack"),
      short: t("common.playBlack"),
    };
    const colorOptions: CSelectOption[] = this.setup.external
      ? [
          {
            value: "random",
            label: t("setup.colorRandom"),
            short: t("common.random"),
          },
          whiteOption,
          blackOption,
        ]
      : [whiteOption, blackOption];
    const value = this.setup.external ? this.lichessAiColor : this.setup.color;
    const note = this.setup.external
      ? this.setupUsesLichessAi()
        ? t("setup.colorNoteAi")
        : t("setup.colorNoteHuman")
      : "";
    return `
      <div class="field">
        <label>${t("setup.color")}</label>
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
              ? t("setup.games.loading")
              : t("setup.games.empty")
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
                    )}${game.rated ? t("setup.games.rated") : ""}${
                      game.opponent.rating ? ` · ${game.opponent.rating}` : ""
                    }</span>
                  </span>
                  <span class="badge ${game.is_my_turn ? "accent" : ""}">${
                    selected
                      ? t("setup.games.selected")
                      : game.is_my_turn
                        ? t("setup.games.yourTurn")
                        : t("setup.games.waiting")
                  }</span>
                </button>
              `;
            })
            .join("");
    return `
      <div class="panel-head">
        <h3 class="subhead">${t("setup.games.title")}</h3>
        <div class="panel-head-actions">
          <button type="button" class="secondary small" data-app-action="setup-lichess-refresh" ${
            this.lichessGamesBusy ? "disabled" : ""
          }>${this.lichessGamesBusy ? t("common.refreshing") : t("common.refresh")}</button>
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
      }>${this.setupMode === "career" ? t("setup.start") : t("setup.startSandbox")}</button>`;
    }
    if (this.setupUsesLichessAi()) {
      const ranked = this.setup.careerMode === "ranked";
      const level = ranked ? this.rankedLichessLevel() : this.lichessAiLevel;
      const estimate = this.lichessLevelEstimate(level);
      const realtime = this.timeConfig().time_mode === "realtime";
      const disabled = !this.lichessValid || this.starting;
      return `
        <button type="button" class="primary wide" data-app-action="setup-lichess-challenge" ${
          disabled ? "disabled" : ""
        }>${t("setup.startLichessAi", {
          mode: ranked ? t("common.rankedShort") : t("common.casualShort"),
          levelKind: ranked ? t("setup.autoLevel") : t("setup.level"),
          level,
          estimate,
        })}</button>
        ${
          !realtime
            ? `<div class="muted small">${t("setup.unlimitedNote")}</div>`
            : ""
        }
      `;
    }
    const canStart =
      this.lichessValid && !this.starting && Boolean(this.lichessSelectedGameId);
    return `<button type="button" class="primary wide" data-app-action="start-lichess-game" ${
      canStart ? "" : "disabled"
    }>${t("setup.startSelectedGame")}</button>`;
  }

  private careerSetupHtml(options: ChessOptions): string {
    const ranked = this.setup.careerMode === "ranked";
    const modeTabs = `
      <div class="sub-tabs">
        <button type="button" class="${ranked ? "active" : ""}" data-app-action="career-mode" data-career-mode="ranked">${t("common.ranked")}</button>
        <button type="button" class="${!ranked ? "active" : ""}" data-app-action="career-mode" data-career-mode="casual">${t("common.casual")}</button>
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
            <label>${t("setup.opponentStrength")}</label>
            <div class="readonly-value">${t("setup.lichessRankedOpponent", { level, estimate })}</div>
            <div class="muted small">${t("setup.lichessRankedNote", { rating: options.career.rating })}</div>
          </div>
        `;
      } else {
        const opponentSelect = `
          <div class="field">
            <label>${t("setup.opponentStrength")}</label>
            ${cselectHtml("setup-lichess-opponent", this.lichessCasualOpponent, [
              {
                value: "ai",
                label: t("setup.lichessAiOption"),
                short: t("setup.lichessAiShort"),
              },
              {
                value: "human",
                label: t("setup.lichessHumanOption"),
                short: t("setup.lichessHumanShort"),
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
              label: t("setup.aiLevelOption", {
                level: value,
                estimate: this.lichessLevelEstimate(value),
              }),
              short: t("setup.aiLevelShort", { level: value }),
            };
          });
          opponentHtml = `
            ${opponentSelect}
            <div class="field">
              <label>${t("setup.lichessAiLevel")}</label>
              ${cselectHtml("lichess-ai-level", String(level), levelOptions)}
              <div class="muted small">${t("setup.lichessAiNote", { level, estimate })}</div>
            </div>
          `;
        } else {
          opponentHtml = `
            ${opponentSelect}
            <div class="field">
              <div class="readonly-value">${t("setup.lichessHumanValue")}</div>
              <div class="muted small">${t("setup.lichessHumanNote")}</div>
            </div>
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
        label: t("setup.engineOption", {
          name: engine.name,
          kind: engine.kind === "builtin" ? t("common.builtin") : t("common.uci"),
          rating: engine.rating,
          unavailable: engine.available ? "" : t("common.unavailableSuffix"),
        }),
        disabled: !engine.available,
      }));
      const selectedEngine = options.engines.find(
        (engine) => engine.id === this.setup.opponentId,
      );
      const strengthControls = ranked
        ? `<div class="info-box">
            ${t("setup.rankedInfo", {
              rating: options.career.rating,
              recommended,
            })}
          </div>`
        : selectedEngine?.kind === "builtin"
          ? `<div class="info-box">
              ${t("setup.casualBuiltinInfo", {
                name: selectedEngine.name,
                rating: selectedEngine.rating,
              })}
            </div>`
          : `<div class="field">
            <label for="casual-rating">${t("setup.casualRatingLabel")}</label>
            <div class="range-row">
              <input id="casual-rating" type="range" min="1320" max="3190" step="10" value="${this.setup.casualRating}" data-field="casual-rating" />
              <span id="casual-rating-value" class="rating-badge">${this.setup.casualRating}</span>
            </div>
            <div class="range-meta">
              <span class="muted">${t("setup.defaultRecommend", {
                recommended,
                rating: options.career.rating,
              })}</span>
              <button type="button" class="link-btn" data-app-action="recommend-casual">${t("setup.useRecommended")}</button>
            </div>
            <div class="muted small">${t("setup.casualRatingNote")}</div>
          </div>`;
      opponentHtml = `
        <div class="field">
          <label>${t("setup.opponentStrength")}</label>
          ${cselectHtml("career-opponent", this.setup.opponentId, engineOptions)}
        </div>
        ${strengthControls}
      `;
    }
    const missingStockfish =
      !this.setup.external && !options.stockfish.available
        ? `<div class="notice warning">
            <div>${t("setup.missingStockfish", {
              version: options.stockfish.version,
            })}</div>
            <button type="button" class="small" data-app-action="open-settings">${t("setup.goSettings")}</button>
          </div>`
        : "";
    const timeNote = this.setup.external
      ? this.setupUsesLichessAi()
        ? t("setup.timeNoteLichessAi")
        : t("setup.timeNoteLichessHuman")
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
          <label>${t("setup.opponentStrength")}</label>
          <div class="readonly-value">${t("setup.lichessHumanValue")}</div>
          <div class="muted small">${t("setup.sandboxLichessNote")}</div>
        </div>
        ${this.lichessGamesListHtml()}
      `;
    } else {
      const opponentColor = otherColor(this.setup.color);
      const side = this.setup.sandbox[opponentColor];
      const engineOptions: CSelectOption[] = [
        {
          value: "human",
          label: t("setup.humanOption"),
          short: t("setup.humanOption"),
        },
        ...options.engines.map((engine) => ({
          value: engine.id,
          label: t("setup.engineOption", {
            name: engine.name,
            kind: engine.kind === "builtin" ? t("common.builtin") : t("common.uci"),
            rating: engine.rating,
            unavailable: engine.available ? "" : t("common.unavailableSuffix"),
          }),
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
                    <label>${t("setup.targetElo")}</label>
                    <input type="number" min="400" max="3500" step="10" value="${escapeHtml(
                      side.targetElo,
                    )}" placeholder="${t("setup.targetEloPlaceholder")}" data-field="sandbox-target-elo" data-color="${opponentColor}" />
                  </div>`
                : ""
            }
            <div class="field compact">
              <label>${t("setup.timeLimit")}</label>
              <input type="number" min="0.05" max="30" step="0.05" value="${
                side.timeLimit
              }" data-field="sandbox-time" data-color="${opponentColor}" />
            </div>
            <div class="field compact">
              <label>${t("setup.searchDepth")}</label>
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
                : `<div class="muted small">${t("setup.builtinNote")}</div>`
            }
          </div>
        `;
      }
      opponentHtml = `
        <div class="field">
          <label>${t("setup.opponentStrength")}</label>
          ${cselectHtml("sandbox-opponent", side.sideId, engineOptions)}
          ${strength}
        </div>
      `;
    }
    const timeNote = this.setup.external ? t("setup.timeNoteLichessHuman") : "";
    return `
      ${this.sourceSelectFieldHtml()}
      ${
        this.setup.external
          ? ""
          : `<div class="muted small">${t("setup.sandboxNote")}</div>`
      }
      ${this.setupColorFieldHtml()}
      ${opponentHtml}
      ${this.timeControlFieldHtml(timeNote)}
      ${
        this.setup.external
          ? ""
          : `<details class="advanced-details">
              <summary>${t("setup.advancedFen")}</summary>
              <div class="field">
                <label for="sandbox-fen">${t("setup.startFen")}</label>
                <input id="sandbox-fen" type="text" value="${escapeHtml(
                  this.setup.sandbox.startFen,
                )}" placeholder="${t("setup.startFenPlaceholder")}" data-field="start-fen" />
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
              <h2>${t("general.title")}</h2>
              <div class="subtitle">${t("general.subtitle")}</div>
            </div>
          </div>
          <div class="header-actions">
            <button type="button" class="secondary small" data-app-action="back-title">${t("common.backTitle")}</button>
          </div>
        </header>
        <main class="settings-page">
          <section class="panel">
            <div class="panel-head"><h2>${t("general.interfaceSection")}</h2></div>
            <div class="field">
              <label>${t("general.uiScale")}</label>
              ${cselectHtml(
                "general-ui-scale",
                String(this.uiScale),
                UI_SCALE_OPTIONS.map((scale) => ({
                  value: String(scale),
                  label:
                    scale === DEFAULT_UI_SCALE
                      ? t("general.uiScaleDefault", { scale })
                      : `${scale}%`,
                  short: `${scale}%`,
                })),
              )}
              <div class="muted small">${t("general.uiScaleHint", {
                current: `<b id="ui-scale-current">${this.uiScale}%</b>`,
              })}</div>
            </div>
            <div class="field">
              <label>${t("general.theme")}</label>
              ${cselectHtml("general-ui-theme", this.uiTheme, [
                { value: "system", label: t("general.themes.system") },
                { value: "light", label: t("general.themes.light") },
                { value: "dark", label: t("general.themes.dark") },
              ])}
              <div class="muted small">${t("general.themeHint")}</div>
            </div>
            <div class="field">
              <label>${t("general.language")}</label>
              ${cselectHtml(
                "general-ui-language",
                this.uiLanguage,
                AVAILABLE_LANGUAGES.map((language) => ({
                  value: language.value,
                  label: language.label,
                })),
              )}
              <div class="muted small">${t("general.languageHint")}</div>
            </div>
          </section>
          <section class="panel">
            <div class="panel-head"><h2>${t("general.updateSection")}</h2></div>
            <label class="checkbox-row">
              <input type="checkbox" id="settings-auto-update" ${
                this.autoCheckUpdate ? "checked" : ""
              } /> ${t("general.autoCheckUpdate")}
            </label>
            <div class="inline-row">
              <button type="button" class="small" data-app-action="update-check" ${
                this.updateBusy ? "disabled" : ""
              }>${this.updateBusy ? t("common.processing") : t("update.check")}</button>
              ${
                this.updateAvailableVersion
                  ? `<button type="button" class="primary small" data-app-action="update-install" ${
                      this.updateBusy ? "disabled" : ""
                    }>${t("update.installButton", {
                      version: escapeHtml(this.updateAvailableVersion),
                    })}</button>`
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
                ? `<div class="notice warning">${t("update.installedRestartNotice")}</div>`
                : ""
            }
            <p class="hint">${t("general.updateHint")}</p>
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
            <div class="page-brand"><h2>${t("settings.title")}</h2></div>
            <div class="header-actions">
              <button type="button" class="secondary small" data-app-action="back-select">${t("common.backSelect")}</button>
              <button type="button" class="secondary small" data-app-action="back-title">${t("common.backTitle")}</button>
            </div>
          </header>
          <div class="panel"><div class="muted">${t("settings.loading")}</div></div>
        </div>
      `;
      return;
    }
    const sandboxActive = this.setupMode === "sandbox";
    const rows = options.engines.map((engine) => this.engineRowHtml(engine, sandboxActive)).join("");
    const stockfishMissing = !options.stockfish.available
      ? `<div class="notice warning">
           <div>${t("settings.stockfishMissing", {
             version: options.stockfish.version,
           })}</div>
           <button type="button" class="small" data-app-action="install-stockfish" ${
             this.installBusy ? "disabled" : ""
           }>${this.installBusy ? t("common.downloading") : t("settings.downloadStockfish")}</button>
         </div>`
      : `<div class="muted small">${t("settings.stockfishProvided", {
          version: options.stockfish.version,
          source: options.stockfish.bundled
            ? t("settings.stockfishBundled")
            : t("settings.stockfishLocal"),
        })}</div>`;
    this.screenRoot.innerHTML = `
      <div class="page-shell">
        <header class="page-header">
          <div class="page-brand">
            <span class="brand-mark small-mark">⚙</span>
            <div>
              <h2>${t("settings.title")}</h2>
              <div class="subtitle">${t("settings.subtitle")}</div>
            </div>
          </div>
          <div class="header-actions">
            <button type="button" class="secondary small" data-app-action="back-select">${t("common.backSelect")}</button>
            <button type="button" class="secondary small" data-app-action="back-title">${t("common.backTitle")}</button>
          </div>
        </header>
        <main class="settings-page">
          <section class="panel">
            <div class="panel-head">
              <h2>${t("settings.enginesSection")}</h2>
              <span class="muted small">${t("settings.engineCount", {
                count: options.engines.length,
              })}</span>
            </div>
            ${stockfishMissing}
            <div class="engine-list">${rows}</div>
            <div class="engine-add">
              <h3 class="subhead">${t("settings.addEngineTitle")}</h3>
              <input id="engine-name" type="text" placeholder="${t("settings.engineNamePlaceholder")}" />
              <input id="engine-path" type="text" placeholder="${t("settings.enginePathPlaceholder")}" />
              <div class="inline-row">
                <input id="engine-rating" type="number" min="100" max="4000" step="10" value="1500" />
                <button type="button" data-app-action="engine-add">${t("settings.addEngine")}</button>
              </div>
            </div>
            <p class="hint">${t("settings.engineHint")}</p>
          </section>
          <section class="panel">
            <div class="panel-head"><h2>${t("settings.boardSection")}</h2></div>
            <div class="field">
              <label>${t("settings.animation")}</label>
              ${cselectHtml(
                "settings-move-animation",
                String(this.moveAnimationMs),
                moveAnimationOptions().map((option) => ({
                  value: String(option.value),
                  label: option.label,
                  short: option.short,
                })),
              )}
              <div class="muted small">${t("settings.animationHint", {
                current: `<b id="move-animation-current">${escapeHtml(
                  moveAnimationShort(this.moveAnimationMs),
                )}</b>`,
              })}</div>
            </div>
            <label class="checkbox-row">
              <input type="checkbox" id="settings-show-annotations" ${
                showAnnotations ? "checked" : ""
              } /> ${t("settings.showAnnotations")}
            </label>
            <label class="checkbox-row">
              <input type="checkbox" id="settings-board-sound" ${
                this.boardSoundEnabled ? "checked" : ""
              } /> ${t("settings.boardSound")}
            </label>
            <label class="checkbox-row">
              <input type="checkbox" id="settings-move-announce" ${
                this.moveAnnounceEnabled ? "checked" : ""
              } /> ${t("settings.moveAnnounce")}
            </label>
            <p class="hint">${t("settings.boardHint")}</p>
          </section>
          <section class="panel">
            <div class="panel-head"><h2>${t("settings.playSection")}</h2></div>
            <label class="checkbox-row">
              <input type="checkbox" id="settings-auto-confirm" ${
                this.autoConfirmMove ? "checked" : ""
              } /> ${t("settings.autoConfirm")}
            </label>
            <p class="hint">${t("settings.autoConfirmHint")}</p>
          </section>
          <section class="panel">
            <div class="panel-head">
              <h2>${t("settings.lichessSection")}</h2>
              <span class="badge ${this.lichessValid ? "accent" : ""}">${
                this.lichessValid
                  ? this.lichessAccount?.username
                    ? t("settings.lichessVerifiedUser", {
                        username: this.lichessAccount.username,
                      })
                    : t("settings.lichessVerified")
                  : this.lichessToken
                    ? t("settings.lichessInvalid")
                    : t("settings.lichessUnconfigured")
              }</span>
            </div>
            <div class="field">
              <label for="settings-lichess-token">${t("settings.lichessTokenLabel")}</label>
              <input
                id="settings-lichess-token"
                type="password"
                autocomplete="off"
                value="${escapeHtml(this.lichessToken)}"
                placeholder="${t("settings.lichessTokenPlaceholder")}"
              />
              <div class="muted small">${t("settings.lichessTokenHint")}</div>
            </div>
            <div class="inline-row">
              <button type="button" class="primary small" data-app-action="lichess-save-token" ${
                this.lichessTokenBusy ? "disabled" : ""
              }>${this.lichessTokenBusy ? t("settings.verifying") : t("settings.saveVerify")}</button>
              <button type="button" class="secondary small" data-app-action="lichess-clear-token" ${
                this.lichessTokenBusy ? "disabled" : ""
              }>${t("settings.clearToken")}</button>
            </div>
            ${
              this.lichessError
                ? `<div class="notice warning">${escapeHtml(this.lichessError)}</div>`
                : ""
            }
            ${
              this.lichessValid && this.lichessAccount
                ? `<div class="info-box compact">${t("settings.lichessConnectedAccount", {
                    account: `<b>${escapeHtml(this.lichessAccount.username)}</b>`,
                    ratings:
                      this.lichessAccount.ratings &&
                      Object.keys(this.lichessAccount.ratings).length > 0
                        ? ` · ${Object.entries(this.lichessAccount.ratings)
                            .map(([key, value]) => `${escapeHtml(key)} ${value}`)
                            .join(" · ")}`
                        : "",
                  })}</div>`
                : ""
            }
            <p class="hint">${t("settings.lichessHint")}</p>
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
          <span class="badge">${engine.kind === "builtin" ? t("common.builtin") : t("common.uci")}</span>
          <span class="availability ${engine.available ? "ok" : "bad"}">${
            engine.available ? t("settings.available") : t("settings.unavailable")
          }</span>
        </div>
        <div class="engine-sub">
          <span>${t("settings.referenceRating", { rating: `<b>${engine.rating}</b>` })}</span>
          ${
            isCustom
              ? `<input type="number" class="mini-input" min="100" max="4000" step="10" value="${engine.rating}" data-engine-rating="${escapeHtml(engine.id)}" />
                 <button type="button" class="small" data-app-action="engine-save" data-engine-id="${escapeHtml(engine.id)}">${t("common.save")}</button>`
              : ""
          }
          ${
            canMeasure || (engine.kind === "uci" && !engine.builtin_default)
              ? `<button type="button" class="small" data-app-action="engine-measure" data-engine-id="${escapeHtml(
                  engine.id,
                )}" ${measureDisabled ? "disabled" : ""}>${measuring ? t("settings.calibrating") : t("settings.calibrateSave")}</button>`
              : ""
          }
          ${
            isCustom
              ? `<button type="button" class="small danger" data-app-action="engine-remove" data-engine-id="${escapeHtml(engine.id)}">${t("common.delete")}</button>`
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
      this.toast(t("toast.engineNamePathRequired"), "error");
      return;
    }
    try {
      await chessProfile({ op: "add_engine", name, path, rating });
      await this.refreshOptions(false);
      this.toast(t("toast.engineAdded", { name }), "info");
    } catch (error) {
      this.toast(t("toast.engineAddFailed", { error: (error as Error).message }), "error");
    }
  }

  private async saveEngineRating(engineId: string): Promise<void> {
    const input = this.root.querySelector<HTMLInputElement>(
      `[data-engine-rating="${CSS.escape(engineId)}"]`,
    );
    if (!input) return;
    const rating = Number(input.value);
    if (!Number.isFinite(rating)) {
      this.toast(t("toast.ratingNumber"), "error");
      return;
    }
    try {
      await chessProfile({ op: "update_engine", id: engineId, rating });
      await this.refreshOptions(false);
      this.toast(t("toast.ratingUpdated"), "info");
    } catch (error) {
      this.toast(t("toast.engineUpdateFailed", { error: (error as Error).message }), "error");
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
          this.toast(t("toast.builtinRating", { rating: measurement.rating }), "info");
        } else {
          const games = measurement.games ?? 0;
          const record =
            games > 0
              ? t("toast.measureRecord", {
                  games,
                  wins: measurement.wins ?? 0,
                  draws: measurement.draws ?? 0,
                  losses: measurement.losses ?? 0,
                })
              : "";
          this.toast(
            t("toast.measureDone", { rating: measurement.rating, record }),
            "info",
          );
        }
      }
      await this.refreshOptions(false);
    } catch (error) {
      this.toast(t("toast.measureFailed", { error: (error as Error).message }), "error");
      await this.refreshOptions(false).catch(() => undefined);
    } finally {
      this.measureBusy = null;
      this.renderSettings();
    }
  }

  private async removeEngine(engineId: string): Promise<void> {
    if (!window.confirm(t("dialogs.removeEngine"))) return;
    try {
      await chessProfile({ op: "remove_engine", id: engineId });
      await this.refreshOptions(false);
      this.toast(t("toast.engineRemoved"), "info");
    } catch (error) {
      this.toast(t("toast.deleteFailed", { error: (error as Error).message }), "error");
    }
  }

  private async resetCareer(): Promise<void> {
    this.disarmCareerReset();
    try {
      await chessProfile({ op: "reset_career" });
      this.casualTouched = false;
      await this.refreshOptions(false);
      this.toast(t("toast.careerReset"), "info");
    } catch (error) {
      this.toast(t("toast.resetFailed", { error: (error as Error).message }), "error");
    }
  }

  private disarmCareerReset(): void {
    this.careerResetArmed = false;
    if (this.careerResetTimer !== null) {
      window.clearTimeout(this.careerResetTimer);
      this.careerResetTimer = null;
    }
  }

  private armCareerReset(): void {
    this.careerResetArmed = true;
    if (this.careerResetTimer !== null) {
      window.clearTimeout(this.careerResetTimer);
    }
    this.careerResetTimer = window.setTimeout(() => {
      this.disarmCareerReset();
      if (this.screen === "select") this.renderSelect();
    }, 6000);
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
      this.toast(t("toast.puzzleStatsReset"), "info");
    } catch (error) {
      this.toast(t("toast.resetFailed", { error: (error as Error).message }), "error");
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
        this.toast(t("toast.stockfishReady"), "info");
      } else {
        this.toast(
          t("toast.installFailed", {
            error: response.message ?? t("toast.installDefaultError"),
          }),
          "error",
        );
      }
      await this.refreshOptions(false);
    } catch (error) {
      this.toast(t("toast.installFailed", { error: (error as Error).message }), "error");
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
      this.toast(t("toast.tokenMissing"), "error");
      return;
    }
    this.lichessToken = token;
    await this.refreshLichessStatus(token);
    if (this.lichessValid) {
      this.toast(t("toast.tokenSaved"), "info");
    } else {
      this.toast(
        t("toast.tokenSaveFailed", { error: this.lichessError || t("settings.tokenInvalid") }),
        "error",
      );
    }
  }

  private async clearLichessToken(): Promise<void> {
    await this.refreshLichessStatus("");
    this.toast(t("toast.tokenCleared"), "info");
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
            <h2>${t("select.puzzleTitle")}</h2>
            <div class="subtitle">${t("puzzles.subtitle")}</div>
          </div>
        </div>
        <div class="header-actions">
          <button type="button" class="secondary small" data-app-action="open-settings">${t("select.settingsTitle")}</button>
          <button type="button" class="secondary small" data-app-action="back-select">${t("puzzles.backChess")}</button>
          <button type="button" class="secondary small" data-app-action="back-title">${t("common.backTitle")}</button>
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
      this.toast(t("toast.lichessGamesFailed", { error: (error as Error).message }), "error");
    } finally {
      this.lichessGamesBusy = false;
      if (this.screen === "setup") this.renderSetup();
    }
  }

  private puzzleDifficultyOptions(): CSelectOption[] {
    const accountRating = this.lichessAccount?.ratings?.puzzle;
    const recommendedLabel = accountRating
      ? t("puzzles.difficultyOptions.recommendedWithRating", {
          rating: accountRating,
        })
      : t("puzzles.difficultyOptions.recommended");
    return [
      {
        value: "recommended",
        label: recommendedLabel,
        short: accountRating
          ? t("puzzles.difficultyOptions.recommendedShortWithRating", {
              rating: accountRating,
            })
          : t("puzzles.difficultyOptions.recommendedShort"),
      },
      ...puzzleDifficultyPresets(),
      {
        value: "custom",
        label: t("puzzles.difficultyOptions.custom"),
        short: t("common.custom"),
      },
    ];
  }

  private puzzleStatsHtml(): string {
    const stats = this.puzzleStats;
    if (!stats) {
      return `
        <section class="panel">
          <div class="panel-head">
            <h2>${t("puzzles.stats.title")}</h2>
          </div>
          <div class="muted small">${t("puzzles.stats.loading")}</div>
        </section>
      `;
    }
    const avg = (value: number | null) => formatAverageRating(value);
    return `
      <section class="panel puzzle-stats-panel">
        <div class="panel-head">
          <h2>${t("puzzles.stats.title")}</h2>
          <div class="panel-head-actions">
            <span class="muted small">${t("puzzles.stats.local")}</span>
            <button
              type="button"
              class="link-btn${this.puzzleStatsResetArmed ? " confirm" : ""}"
              data-app-action="reset-puzzle-stats"
            >${this.puzzleStatsResetArmed ? t("puzzles.stats.resetArmed") : t("puzzles.stats.reset")}</button>
          </div>
        </div>
        <details class="career-fold puzzle-stats-fold" open>
          <summary class="subhead">${t("puzzles.stats.details")}</summary>
          <div class="puzzle-stats-grid">
            <div class="puzzle-stat-card">
              <span>${t("puzzles.stats.successfulMoves")}</span>
              <b>${stats.successful_moves}</b>
            </div>
            <div class="puzzle-stat-card">
              <span>${t("puzzles.stats.failedMoves")}</span>
              <b>${stats.failed_moves}</b>
            </div>
            <div class="puzzle-stat-card wide">
              <span>${t("puzzles.stats.completed")}</span>
              <b>${stats.completed_count}</b>
              <em>${t("puzzles.stats.avgRating", {
                rating: avg(stats.completed_avg_rating),
              })}</em>
            </div>
            <div class="puzzle-stat-card wide">
              <span>${t("puzzles.stats.solvedWithoutAnswer")}</span>
              <b>${stats.solved_without_answer_count}</b>
              <em>${t("puzzles.stats.avgRating", {
                rating: avg(stats.solved_without_answer_avg_rating),
              })}</em>
            </div>
            <div class="puzzle-stat-card wide">
              <span>${t("puzzles.stats.noHint")}</span>
              <b>${stats.no_hint_count}</b>
              <em>${t("puzzles.stats.avgRating", {
                rating: avg(stats.no_hint_avg_rating),
              })}</em>
            </div>
            <div class="puzzle-stat-card wide">
              <span>${t("puzzles.stats.noWrong")}</span>
              <b>${stats.no_wrong_count}</b>
              <em>${t("puzzles.stats.avgRating", {
                rating: avg(stats.no_wrong_avg_rating),
              })}</em>
            </div>
            <div class="puzzle-stat-card wide">
              <span>${t("puzzles.stats.perfect")}</span>
              <b>${stats.perfect_count}</b>
              <em>${t("puzzles.stats.avgRating", {
                rating: avg(stats.perfect_avg_rating),
              })}</em>
            </div>
            <div class="puzzle-stat-card wide">
              <span>${t("puzzles.stats.activity")}</span>
              <b>${stats.hints_used} / ${stats.answers_viewed} / ${stats.skipped_count}</b>
              <em>${t("puzzles.stats.skipHint")}</em>
            </div>
          </div>
        </details>
      </section>
    `;
  }

  private renderLichessPuzzles(): void {
    const puzzle = this.lichessPuzzle;
    const busy = this.lichessPuzzleBusy || !this.lichessValid;
    let body = `<div class="muted">${t("puzzles.emptyHint")}</div>`;
    if (!this.lichessValid) {
      body = `
        <div class="notice warning">
          <div>${t("puzzles.tokenRequired")}</div>
          <button type="button" class="small" data-app-action="open-settings">${t("puzzles.goSettings")}</button>
        </div>
      `;
    } else if (puzzle) {
      const themes =
        puzzle.themes.length > 0
          ? puzzle.themes.map((theme) => escapeHtml(theme)).join(" · ")
          : "—";
      const checkText = puzzle.check ? t("puzzles.checkSuffix") : "";
      const hint = this.lichessPuzzleHint;
      const hintBusy = this.lichessPuzzleHintBusy || busy;
      const hintedPiece = hint?.piece ? pieceName(hint.piece) : "";
      const hintColor = hint?.color ? sideLabel(hint.color) : sideLabel(puzzle.turn);
      let hintText = "";
      if (hint && hint.stage === "piece" && hint.from) {
        hintText = t("puzzles.hintPiece", {
          color: escapeHtml(hintColor),
          piece: escapeHtml(hintedPiece),
          from: escapeHtml(hint.from),
        });
      } else if (hint && hint.stage === "solution") {
        const line = (hint.line ?? []).map((item) => escapeHtml(item)).join(" ");
        const coordinates =
          hint.from && hint.to
            ? t("puzzles.hintCoords", {
                from: escapeHtml(hint.from),
                to: escapeHtml(hint.to),
              })
            : "";
        hintText = t("puzzles.hintSolution", {
          line: line || escapeHtml(hint.san ?? ""),
          coordinates,
        });
      }
      const hintButtons = puzzle.solved
        ? ""
        : !hint
          ? `<button type="button" class="secondary small" data-app-action="lichess-puzzle-hint" ${
              hintBusy ? "disabled" : ""
            }>${this.lichessPuzzleHintBusy ? t("puzzles.hintBusy") : t("puzzles.hint")}</button>`
          : hint.stage === "piece"
            ? `<button type="button" class="primary small" data-app-action="lichess-puzzle-solution" ${
                hintBusy ? "disabled" : ""
              }>${this.lichessPuzzleHintBusy ? t("puzzles.solutionBusy") : t("puzzles.viewSolution")}</button>`
            : "";
      body = `
        <div class="lichess-puzzle-meta">
          <span class="badge accent">${t("puzzles.puzzleId", {
            id: escapeHtml(puzzle.id),
          })}</span>
          <span class="muted small">${t("puzzles.difficultyMeta", {
            rating: puzzle.rating ?? "—",
            attempts: puzzle.plays
              ? t("puzzles.attempts", { count: puzzle.plays })
              : "",
          })}</span>
          <span class="badge">${puzzle.solved
            ? t("puzzles.completed")
            : t("puzzles.progress", {
                index: puzzle.index,
                total: puzzle.solution_length,
              })}</span>
        </div>
        <div id="lichess-puzzle-board" class="board lichess-board"></div>
        <div class="status-row">
          <div class="game-status">${
            puzzle.solved
              ? t("puzzles.solvedStatus")
              : t("puzzles.yourTurn", {
                  side: escapeHtml(sideLabel(puzzle.turn)),
                  check: checkText,
                })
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
        ${puzzle.wrong
          ? `<div class="muted small">${t("puzzles.wrongHint", {
              themes: escapeHtml(themes),
            })}</div>`
          : ""}
        <div class="muted small">${t("puzzles.themes", { themes })}</div>
      `;
    }
    const customRatingHtml =
      this.lichessPuzzleDifficulty === "custom"
        ? `
          <div class="field compact puzzle-custom-rating-field">
            <label for="puzzle-custom-rating">${t("puzzles.customRating")}</label>
            <input
              id="puzzle-custom-rating"
              type="number"
              min="400"
              max="3500"
              step="10"
              value="${Number.isFinite(this.lichessPuzzleCustomRating) ? this.lichessPuzzleCustomRating : 1500}"
            />
            <div class="muted small">${t("puzzles.customRatingHint")}</div>
          </div>
        `
        : "";
    const actionLabel = this.lichessPuzzleBusy
      ? t("puzzles.loading")
      : puzzle
        ? t("puzzles.next")
        : t("puzzles.fetch");
    this.screenRoot.innerHTML = `
      <div class="page-shell">
        ${this.lichessPuzzleHeader()}
        <main class="settings-page">
          <section class="panel">
            <div class="panel-head">
              <h2>${t("puzzles.sectionTitle")}</h2>
              <span class="muted small">${t("puzzles.sectionSubtitle")}</span>
            </div>
            <div class="puzzle-toolbar">
              <div class="field compact puzzle-difficulty-field">
                <label>${t("puzzles.difficulty")}</label>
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
      this.toast(t("toast.tokenRequired"), "warning");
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
            t("audio.puzzleLoaded", { side: sideLabel(this.lichessPuzzle.turn) }),
            true,
          );
        }
      }
    } catch (error) {
      this.toast(t("toast.puzzleLoadFailed", { error: (error as Error).message }), "error");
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
              moveText
                ? t("audio.puzzleCorrectMove", { move: moveText })
                : t("audio.puzzleCorrect"),
              true,
            );
          }
        }
      }
    } catch (error) {
      this.toast(t("toast.puzzleMoveFailed", { error: (error as Error).message }), "error");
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
      this.toast(t("toast.puzzleHintFailed", { error: (error as Error).message }), "error");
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

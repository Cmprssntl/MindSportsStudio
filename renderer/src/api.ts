import type {
  ChessOptions,
  HealthPayload,
  ProfileResponse,
  SessionView,
} from "./types";
import type { CatalogGame } from "./types";

export async function api<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  let payload: unknown = null;
  const text = await response.text();
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch {
      payload = { error: text };
    }
  }
  if (!response.ok) {
    const message =
      payload && typeof payload === "object" && "error" in payload
        ? String((payload as { error: unknown }).error)
        : `HTTP ${response.status}`;
    throw new Error(message);
  }
  return payload as T;
}

export function postJson<T>(url: string, body: unknown): Promise<T> {
  return api<T>(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export const getHealth = () => api<HealthPayload>("/api/health");
export const getCatalog = () => api<{ games: CatalogGame[] }>("/api/catalog");

export interface AppSettings {
  ui_scale?: number;
  ui_theme?: string;
  ui_language?: string;
  animation_ms?: number;
  auto_check_update?: boolean;
  auto_confirm_move?: boolean;
  board_sound_enabled?: boolean;
  move_announce_enabled?: boolean;
  lichess_api_token?: string;
  [key: string]: unknown;
}

export const getSettings = () => api<AppSettings>("/api/settings");

export const saveSettings = (settings: AppSettings) =>
  postJson<AppSettings>("/api/settings", settings);

export const getChessOptions = () => api<ChessOptions>("/api/games/chess/options");

export const chessProfile = (body: Record<string, unknown>) =>
  postJson<ProfileResponse>("/api/games/chess/profiles", body);

export const lichessProfile = (body: Record<string, unknown>) =>
  postJson<Record<string, unknown>>("/api/games/chess/profiles", body);

export const createChessSession = (config: Record<string, unknown>) =>
  postJson<SessionView>("/api/games/chess/sessions", config);

export const getSession = (sessionId: string) =>
  api<SessionView>(`/api/sessions/${encodeURIComponent(sessionId)}`);

export const sendAction = (sessionId: string, action: Record<string, unknown>) =>
  postJson<SessionView>(
    `/api/sessions/${encodeURIComponent(sessionId)}/actions`,
    { action },
  );

export const deleteSession = (sessionId: string) =>
  api<{ ok: boolean }>(`/api/sessions/${encodeURIComponent(sessionId)}`, {
    method: "DELETE",
  });

export const exitApp = () =>
  postJson<{ ok: boolean }>("/api/app/exit", {});

export interface UpdateRelease {
  version: string;
  tag?: string;
  kind?: string;
  url?: string;
  sha256?: string | null;
}

export interface UpdateCheckResult {
  current_version: string;
  latest_version: string;
  update_available: boolean;
  release?: UpdateRelease | null;
  releases?: UpdateRelease[];
  error?: string | null;
  manual?: boolean;
}

export interface UpdateInstallResult {
  ok: boolean;
  restart_required?: boolean;
  requires_confirmation?: boolean;
  error?: string;
  up_to_date?: boolean;
  pending?: Record<string, unknown> | null;
}

export const getUpdateStatus = () =>
  api<Record<string, unknown>>("/api/app/update/status");

export const checkUpdate = (manual = true) =>
  postJson<UpdateCheckResult>("/api/app/update/check", { manual });

export const installUpdate = (
  targetVersion: string | null,
  confirmOverwrite = false,
) =>
  postJson<UpdateInstallResult>("/api/app/update/install", {
    target_version: targetVersion,
    confirm_overwrite: confirmOverwrite,
  });

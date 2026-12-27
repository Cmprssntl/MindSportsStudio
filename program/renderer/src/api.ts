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
  animation_ms?: number;
  [key: string]: unknown;
}

export const getSettings = () => api<AppSettings>("/api/settings");

export const saveSettings = (settings: AppSettings) =>
  postJson<AppSettings>("/api/settings", settings);

export const getChessOptions = () => api<ChessOptions>("/api/games/chess/options");

export const chessProfile = (body: Record<string, unknown>) =>
  postJson<ProfileResponse>("/api/games/chess/profiles", body);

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

export type BoardSoundKind = "move" | "capture" | "check" | "start" | "end";

function postAudio(payload: Record<string, unknown>): void {
  if (typeof fetch !== "function") return;
  try {
    void fetch("/api/audio/play", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      keepalive: true,
    }).catch(() => undefined);
  } catch {
    // Audio is best-effort; never break gameplay if the request fails.
  }
}

export function playBoardSound(kind: BoardSoundKind, enabled: boolean): void {
  if (!enabled) return;
  postAudio({ type: "sound", name: kind });
}

export function announceBoardMove(text: string, enabled: boolean): void {
  if (!enabled || !text.trim()) return;
  postAudio({ type: "announce", text });
}

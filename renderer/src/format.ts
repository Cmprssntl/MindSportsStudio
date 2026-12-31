export const REASON_LABELS: Record<string, string> = {
  checkmate: "将死",
  resignation: "认输",
  "time forfeit": "超时",
  stalemate: "逼和",
  "insufficient material": "子力不足",
  "50-move rule": "50 回合规则",
  "75-move rule": "75 回合规则",
  "threefold repetition": "三次重复局面",
  "fivefold repetition": "五次重复局面",
  agreement: "协议和棋（请和）",
};

export const TIME_CATEGORY_LABELS: Record<string, string> = {
  bullet: "超快棋",
  blitz: "快棋",
  rapid: "中速棋",
  classical: "慢棋",
  unlimited: "不限时",
  custom: "自定义",
};

export const ANNOTATION_LABELS: Record<string, string> = {
  brilliant: "妙着",
  good: "好着",
  normal: "一般",
  inaccuracy: "可疑",
  mistake: "错着",
  blunder: "败着",
};

export const PIECE_NAMES: Record<string, string> = {
  P: "兵",
  N: "马",
  B: "象",
  R: "车",
  Q: "后",
  K: "王",
};

export type SideColor = "white" | "black";

export function escapeHtml(value: unknown): string {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

export function sideLabel(color: SideColor): string {
  return color === "white" ? "白方" : "黑方";
}

export function otherColor(color: SideColor): SideColor {
  return color === "white" ? "black" : "white";
}

export function reasonLabel(reason: string): string {
  return REASON_LABELS[reason] ?? reason;
}

export function formatClock(ms: number): string {
  const safe = Math.max(0, ms);
  const totalSeconds = safe / 1000;
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = Math.floor(totalSeconds % 60);
  if (safe < 10_000) {
    const tenths = Math.floor((safe % 1000) / 100);
    return `${minutes}:${String(seconds).padStart(2, "0")}.${tenths}`;
  }
  return `${minutes}:${String(seconds).padStart(2, "0")}`;
}

export function formatSeconds(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "—";
  const safe = Math.max(0, Number(ms));
  const seconds = safe / 1000;
  if (seconds < 10) return `${seconds.toFixed(2)} 秒`;
  if (seconds < 60) return `${seconds.toFixed(1)} 秒`;
  const minutes = Math.floor(seconds / 60);
  const rest = Math.round(seconds % 60);
  return `${minutes} 分 ${String(rest).padStart(2, "0")} 秒`;
}

export function formatCp(cp: number | null | undefined): string {
  if (cp === null || cp === undefined) return "—";
  const value = Number(cp);
  const pawns = value / 100;
  return `${pawns >= 0 ? "+" : ""}${pawns.toFixed(2)}`;
}

export function formatAverageCp(cp: number | null | undefined): string {
  if (cp === null || cp === undefined) return "—";
  return `${Number(cp).toFixed(1)} 厘兵`;
}

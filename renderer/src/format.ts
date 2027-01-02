import { hasTranslation, t } from "./i18n";

const REASON_KEYS: Record<string, string> = {
  checkmate: "checkmate",
  resignation: "resignation",
  "time forfeit": "timeForfeit",
  stalemate: "stalemate",
  "insufficient material": "insufficientMaterial",
  "50-move rule": "fiftyMoveRule",
  "75-move rule": "seventyFiveMoveRule",
  "threefold repetition": "threefoldRepetition",
  "fivefold repetition": "fivefoldRepetition",
  agreement: "agreement",
};

const TIME_CATEGORY_KEYS: Record<string, string> = {
  bullet: "bullet",
  blitz: "blitz",
  rapid: "rapid",
  classical: "classical",
  unlimited: "unlimited",
  custom: "custom",
};

const ANNOTATION_KEYS: Record<string, string> = {
  brilliant: "brilliant",
  good: "good",
  normal: "normal",
  inaccuracy: "inaccuracy",
  mistake: "mistake",
  blunder: "blunder",
};

const PIECE_KEYS: Record<string, string> = {
  P: "pawn",
  N: "knight",
  B: "bishop",
  R: "rook",
  Q: "queen",
  K: "king",
};

export type SideColor = "white" | "black";

export function pieceName(piece: string): string {
  const key = PIECE_KEYS[piece.toUpperCase()];
  return key ? t(`format.pieces.${key}`) : piece;
}

export function annotationLabel(category: string): string {
  const key = ANNOTATION_KEYS[category];
  return key ? t(`format.annotations.${key}`) : category;
}

export function timeCategoryLabel(category: string): string {
  const key = TIME_CATEGORY_KEYS[category];
  return key ? t(`format.timeCategories.${key}`) : category;
}

export function spokenSquare(square: string): string {
  const file = (square[0] ?? "").toLowerCase();
  const rank = Number(square[1]);
  const rankKey = `format.spoken.ranks.${rank}`;
  const rankText =
    Number.isInteger(rank) && hasTranslation(rankKey)
      ? t(rankKey)
      : Number.isInteger(rank)
        ? String(rank)
        : square.slice(1);
  return t("format.spoken.square", { file, rank: rankText });
}

export interface SpokenMoveInput {
  color: SideColor;
  piece?: string | null;
  from: string;
  to: string;
  capture?: string | boolean | null;
  promotion?: string | null;
  castle?: string | null;
  check?: boolean;
}

export function spokenMoveAnnouncement(move: SpokenMoveInput): string {
  const side = sideLabel(move.color);
  const check = move.check ? t("format.spoken.checkSuffix") : "";
  if (move.castle === "kingside") {
    return t("format.spoken.castleKingside", { side, check });
  }
  if (move.castle === "queenside") {
    return t("format.spoken.castleQueenside", { side, check });
  }
  const piece = move.piece ? pieceName(move.piece) : t("format.pieces.pawn");
  const from = spokenSquare(move.from);
  const to = spokenSquare(move.to);
  if (move.promotion) {
    const promoted = pieceName(move.promotion);
    return t("format.spoken.promotion", { side, from, to, promoted, check });
  }
  let text = t("format.spoken.move", { side, piece, from, to });
  if (move.capture) {
    if (
      typeof move.capture === "string" &&
      /^[pnbrqkPNBRQK]$/.test(move.capture)
    ) {
      const capturedColor =
        move.capture === move.capture.toUpperCase()
          ? sideLabel("white")
          : sideLabel("black");
      const capturedPiece = pieceName(move.capture);
      text += t("format.spoken.capturePiece", { capturedColor, capturedPiece });
    } else {
      text += t("format.spoken.captureGeneric");
    }
  }
  return `${text}${check}`;
}

export function escapeHtml(value: unknown): string {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

export function sideLabel(color: SideColor): string {
  return color === "white"
    ? t("format.sides.white")
    : t("format.sides.black");
}

export function otherColor(color: SideColor): SideColor {
  return color === "white" ? "black" : "white";
}

export function reasonLabel(reason: string): string {
  const key = REASON_KEYS[reason];
  return key ? t(`format.reasons.${key}`) : reason;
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
  if (seconds < 10) {
    return t("format.secondsPrecise", { seconds: seconds.toFixed(2) });
  }
  if (seconds < 60) {
    return t("format.secondsShort", { seconds: seconds.toFixed(1) });
  }
  const minutes = Math.floor(seconds / 60);
  const rest = Math.round(seconds % 60);
  return t("format.minutesSeconds", {
    minutes,
    seconds: String(rest).padStart(2, "0"),
  });
}

export function formatCp(cp: number | null | undefined): string {
  if (cp === null || cp === undefined) return "—";
  const value = Number(cp);
  const pawns = value / 100;
  return `${pawns >= 0 ? "+" : ""}${pawns.toFixed(2)}`;
}

export function formatAverageCp(cp: number | null | undefined): string {
  if (cp === null || cp === undefined) return "—";
  return t("format.centipawns", { value: Number(cp).toFixed(1) });
}

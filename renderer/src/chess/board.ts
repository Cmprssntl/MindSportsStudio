import type { LegalMove, SnapshotPiece } from "../types";

const FILES = ["a", "b", "c", "d", "e", "f", "g", "h"];

export interface BoardAnimationMove {
  from: string;
  to: string;
  color: "white" | "black";
  type: string;
}

export interface BoardAnimationCapture {
  square: string;
  color: "white" | "black";
  type: string;
}

export interface BoardAnimation {
  moves: BoardAnimationMove[];
  captures?: BoardAnimationCapture[];
  duration?: number;
}

export interface BoardArrow {
  from: string;
  to: string;
  kind: "hint" | "replay";
}

export interface BoardView {
  pieces: SnapshotPiece[];
  flipped: boolean;
  selected: string | null;
  legal: LegalMove[];
  lastMove: { from: string; to: string } | null;
  hint: BoardArrow | null;
  hintSquare?: string | null;
  replayArrow: BoardArrow | null;
  captureSquare: string | null;
  checkSquare: string | null;
  annotation: { symbol: string; category: string; square: string } | null;
  outcomeBadges: Array<{ symbol: string; square: string | null }>;
  animation: BoardAnimation | null;
  interactive?: boolean;
}

export function pieceImageSrc(color: "white" | "black", type: string): string {
  return `/pieces/${color === "white" ? "w" : "b"}${type.toUpperCase()}.svg`;
}

export function pieceImgHtml(
  color: "white" | "black",
  type: string,
  extraClass = "",
): string {
  const cls = `piece ${color} ${extraClass}`.trim();
  return `<img class="${cls}" src="${pieceImageSrc(color, type)}" alt="" draggable="false" />`;
}

export function squareToRowCol(
  square: string,
  flipped: boolean,
): { row: number; col: number } {
  const file = FILES.indexOf(square[0]);
  const rank = Number(square[1]);
  return {
    row: flipped ? rank - 1 : 8 - rank,
    col: flipped ? 7 - file : file,
  };
}

export function piecesFromFen(fen: string): SnapshotPiece[] {
  const placement = (fen || "").split(" ")[0] || "";
  const pieces: SnapshotPiece[] = [];
  placement.split("/").forEach((rankText, index) => {
    const rank = 8 - index;
    let file = 0;
    for (const ch of rankText) {
      if (/\d/.test(ch)) {
        file += Number(ch);
        continue;
      }
      const type = ch.toLowerCase();
      if ("pnbrqk".includes(type) && file < 8) {
        const color = ch === ch.toUpperCase() ? "white" : "black";
        pieces.push({
          square: `${FILES[file]}${rank}`,
          color,
          type,
          piece: ch,
        });
        file += 1;
      }
    }
  });
  return pieces;
}

export function kingsFromPieces(
  pieces: SnapshotPiece[],
): { white: string | null; black: string | null } {
  let white: string | null = null;
  let black: string | null = null;
  for (const piece of pieces) {
    if (piece.type === "k") {
      if (piece.color === "white") white = piece.square;
      else black = piece.square;
    }
  }
  return { white, black };
}

function arrowSvg(arrow: BoardArrow, flipped: boolean): string {
  const from = squareToRowCol(arrow.from, flipped);
  const to = squareToRowCol(arrow.to, flipped);
  const sx = from.col + 0.5;
  const sy = from.row + 0.5;
  const ex = to.col + 0.5;
  const ey = to.row + 0.5;
  const dx = ex - sx;
  const dy = ey - sy;
  const length = Math.hypot(dx, dy);
  if (length < 0.01) return "";
  const ux = dx / length;
  const uy = dy / length;
  const px = -uy;
  const py = ux;
  const headLen = 0.42;
  const headWidth = 0.3;
  const shaftWidth = 0.13;
  const baseX = ex - ux * headLen;
  const baseY = ey - uy * headLen;
  const shaftEndX = ex - ux * headLen * 0.8;
  const shaftEndY = ey - uy * headLen * 0.8;
  const color = arrow.kind === "hint" ? "rgb(38,196,168)" : "rgb(245,158,11)";
  const opacity = arrow.kind === "hint" ? "0.82" : "0.86";
  const points = [
    `${ex.toFixed(3)},${ey.toFixed(3)}`,
    `${(baseX + px * headWidth).toFixed(3)},${(baseY + py * headWidth).toFixed(3)}`,
    `${(baseX - px * headWidth).toFixed(3)},${(baseY - py * headWidth).toFixed(3)}`,
  ].join(" ");
  return `
    <svg class="board-arrow-layer" viewBox="0 0 8 8" preserveAspectRatio="none" aria-hidden="true">
      <line x1="${sx.toFixed(3)}" y1="${sy.toFixed(3)}" x2="${shaftEndX.toFixed(3)}" y2="${shaftEndY.toFixed(3)}"
        stroke="${color}" stroke-opacity="${opacity}" stroke-width="${shaftWidth}" stroke-linecap="round" />
      <polygon points="${points}" fill="${color}" fill-opacity="${opacity}" />
      <circle cx="${sx.toFixed(3)}" cy="${sy.toFixed(3)}" r="0.10" fill="${color}" fill-opacity="${opacity}" />
    </svg>
  `;
}

function badgePosition(
  square: string | null,
  flipped: boolean,
  corner: "top-right" | "bottom-right",
): { left: number; top: number } {
  if (!square) {
    return { left: (7.72 / 8) * 100, top: (0.28 / 8) * 100 };
  }
  const { row, col } = squareToRowCol(square, flipped);
  const centerRow = corner === "top-right" ? row + 0.18 : row + 0.82;
  return {
    left: ((col + 0.82) / 8) * 100,
    top: (centerRow / 8) * 100,
  };
}

const STANDARD_BACK_RANK = ["r", "n", "b", "q", "k", "b", "n", "r"];

function standardPieces(): SnapshotPiece[] {
  const pieces: SnapshotPiece[] = [];
  for (let file = 0; file < 8; file += 1) {
    const name = FILES[file];
    for (let rank = 1; rank <= 8; rank += 1) {
      let color: "white" | "black" | null = null;
      let type = "";
      if (rank === 1 || rank === 2) {
        color = "white";
        type = rank === 1 ? STANDARD_BACK_RANK[file] : "p";
      } else if (rank === 7 || rank === 8) {
        color = "black";
        type = rank === 8 ? STANDARD_BACK_RANK[file] : "p";
      }
      if (color && type) {
        const piece = color === "white" ? type.toUpperCase() : type;
        pieces.push({ square: `${name}${rank}`, color, type, piece });
      }
    }
  }
  return pieces;
}

export function renderBoard(container: HTMLElement, view: BoardView): void {
  const pieces = new Map<string, SnapshotPiece>();
  for (const piece of view.pieces) {
    pieces.set(piece.square, piece);
  }

  const legalTargets = new Set<string>();
  const legalCaptures = new Set<string>();
  if (view.selected) {
    for (const move of view.legal) {
      if (move.from === view.selected) {
        legalTargets.add(move.to);
        if (move.capture) legalCaptures.add(move.to);
      }
    }
  }

  const lastFrom = view.lastMove?.from ?? null;
  const lastTo = view.lastMove?.to ?? null;
  const animation = view.animation;
  const animationDestinations = new Set<string>();
  if (animation) {
    for (const move of animation.moves) animationDestinations.add(move.to);
  }

  const flipped = view.flipped;
  const rankOrder = flipped
    ? [1, 2, 3, 4, 5, 6, 7, 8]
    : [8, 7, 6, 5, 4, 3, 2, 1];
  const fileOrder = flipped
    ? [7, 6, 5, 4, 3, 2, 1, 0]
    : [0, 1, 2, 3, 4, 5, 6, 7];

  const html: string[] = [];
  rankOrder.forEach((rank, visualRow) => {
    fileOrder.forEach((file, visualCol) => {
      const square = `${FILES[file]}${rank}`;
      const isLight = (file + rank) % 2 === 0;
      const classes = ["square", isLight ? "light" : "dark"];
      if (view.interactive === false) classes.push("idle");
      if (square === lastFrom || square === lastTo) classes.push("last-move");
      if (square === view.selected) classes.push("selected");
      if (square === view.hintSquare) classes.push("hint");
      if (legalTargets.has(square)) {
        classes.push("legal");
        if (legalCaptures.has(square) || pieces.has(square)) {
          classes.push("legal-capture");
        }
      }
      if (square === view.captureSquare) classes.push("capture-target");
      if (square === view.checkSquare) classes.push("in-check");

      const piece = pieces.get(square);
      const parts: string[] = [];
      if (visualRow === 7) {
        parts.push(`<span class="coord file">${FILES[file]}</span>`);
      }
      if (visualCol === 7) {
        parts.push(`<span class="coord rank">${rank}</span>`);
      }
      if (piece) {
        const hidden = animationDestinations.has(square) ? "anim-hidden" : "";
        parts.push(
          `<img class="piece ${piece.color} ${hidden}" data-piece-square="${square}" src="${pieceImageSrc(
            piece.color,
            piece.type,
          )}" alt="" draggable="false" />`,
        );
      }
      html.push(
        `<button type="button" class="${classes.join(" ")}" data-square="${square}" aria-label="${square}">${parts.join("")}</button>`,
      );
    });
  });

  container.innerHTML = html.join("");

  const overlays: string[] = [];
  if (view.hint) overlays.push(arrowSvg(view.hint, flipped));
  if (view.replayArrow) overlays.push(arrowSvg(view.replayArrow, flipped));

  if (view.captureSquare) {
    const pos = badgePosition(view.captureSquare, flipped, "top-right");
    overlays.push(
      `<span class="board-badge capture-badge" style="left:${pos.left}%;top:${pos.top}%">×</span>`,
    );
  }
  if (view.annotation && view.annotation.symbol) {
    const pos = badgePosition(view.annotation.square, flipped, "bottom-right");
    const color = annotationColor(view.annotation.category);
    overlays.push(
      `<span class="board-badge annotation-badge" title="${view.annotation.category}" style="left:${pos.left}%;top:${pos.top}%;background:${color}">${view.annotation.symbol}</span>`,
    );
  }
  for (const badge of view.outcomeBadges) {
    const pos = badgePosition(badge.square, flipped, "top-right");
    const color = badge.symbol === "#" ? "rgb(220,76,76)" : "rgb(76,127,220)";
    overlays.push(
      `<span class="board-badge outcome-badge" style="left:${pos.left}%;top:${pos.top}%;background:${color}">${badge.symbol}</span>`,
    );
  }
  if (overlays.length > 0) {
    container.insertAdjacentHTML("beforeend", overlays.join(""));
  }

  if (animation && animation.moves.length > 0) {
    const reducedMotion =
      typeof window !== "undefined" &&
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reducedMotion) {
      container
        .querySelectorAll(".anim-hidden")
        .forEach((el) => el.classList.remove("anim-hidden"));
    } else {
      const duration = animation.duration ?? 200;
      // Keep captured pieces on the board while the attacker travels, then
      // fade them out right as the moving piece lands.
      for (const capture of animation.captures ?? []) {
        const { row, col } = squareToRowCol(capture.square, flipped);
        const ghost = document.createElement("img");
        ghost.className = `piece ${capture.color} animation-captured`;
        ghost.src = pieceImageSrc(capture.color, capture.type);
        ghost.alt = "";
        ghost.draggable = false;
        ghost.style.left = `${col * 12.5}%`;
        ghost.style.top = `${row * 12.5}%`;
        container.appendChild(ghost);
        const fade = ghost.animate(
          [
            { opacity: 1, offset: 0 },
            { opacity: 1, offset: 0.68 },
            { opacity: 0, offset: 1 },
          ],
          {
            duration,
            easing: "ease-in",
            fill: "forwards",
          },
        );
        const removeGhost = () => {
          if (ghost.isConnected) ghost.remove();
        };
        fade.onfinish = removeGhost;
        fade.oncancel = removeGhost;
      }
      let remaining = animation.moves.length;
      const finishOne = () => {
        remaining -= 1;
        if (remaining <= 0) {
          container
            .querySelectorAll(".anim-hidden")
            .forEach((el) => el.classList.remove("anim-hidden"));
        }
      };
      for (const move of animation.moves) {
        const from = squareToRowCol(move.from, flipped);
        const to = squareToRowCol(move.to, flipped);
        const img = document.createElement("img");
        img.className = `piece ${move.color} animation-piece`;
        img.src = pieceImageSrc(move.color, move.type);
        img.alt = "";
        img.draggable = false;
        img.style.left = `${from.col * 12.5}%`;
        img.style.top = `${from.row * 12.5}%`;
        container.appendChild(img);
        const deltaX = (to.col - from.col) * 100;
        const deltaY = (to.row - from.row) * 100;
        const anim = img.animate(
          [
            { transform: "translate(0%, 0%)" },
            { transform: `translate(${deltaX}%, ${deltaY}%)` },
          ],
          {
            duration,
            easing: "cubic-bezier(0.22, 0.61, 0.36, 1)",
            fill: "forwards",
          },
        );
        const cleanup = () => {
          // A newer board render may already have replaced this node; do not
          // unhide pieces in that newer board from a stale animation callback.
          if (!img.isConnected) return;
          img.remove();
          finishOne();
        };
        anim.onfinish = cleanup;
        anim.oncancel = cleanup;
      }
    }
  }
}

export function annotationColor(category: string): string {
  return (
    {
      brilliant: "#34d399",
      good: "#a3e635",
      inaccuracy: "#fbbf24",
      mistake: "#fb923c",
      blunder: "#f87171",
      normal: "#8b93a5",
    }[category] ?? "#8b93a5"
  );
}

export function renderPromotion(
  container: HTMLElement,
  color: "white" | "black",
  toSquare: string,
  flipped: boolean,
): void {
  const { row, col } = squareToRowCol(toSquare, flipped);
  const direction = row <= 3 ? 1 : -1;
  const rows = [0, 1, 2, 3].map((index) =>
    Math.max(0, Math.min(7, row + direction * index)),
  );
  const minRow = Math.min(...rows);
  const maxRow = Math.max(...rows);
  const ordered: Array<[string, string]> =
    direction === 1
      ? [
          ["q", "后"],
          ["r", "车"],
          ["b", "象"],
          ["n", "马"],
        ]
      : [
          ["n", "马"],
          ["b", "象"],
          ["r", "车"],
          ["q", "后"],
        ];
  container.innerHTML = `
    <div class="promotion-column" style="left:${col * 12.5}%;top:${minRow * 12.5}%;width:12.5%;height:${(maxRow - minRow + 1) * 12.5}%">
      ${ordered
        .map(
          ([type, label]) =>
            `<button type="button" class="promotion-choice" data-promotion="${type}" title="${label}">
              <img src="${pieceImageSrc(color, type)}" alt="${label}" draggable="false" />
            </button>`,
        )
        .join("")}
    </div>
  `;
  container.classList.remove("hidden");
}

export function renderIdleBoard(container: HTMLElement): void {
  renderBoard(container, {
    pieces: standardPieces(),
    flipped: false,
    selected: null,
    legal: [],
    lastMove: null,
    hint: null,
    replayArrow: null,
    captureSquare: null,
    checkSquare: null,
    annotation: null,
    outcomeBadges: [],
    animation: null,
    interactive: false,
  });
}

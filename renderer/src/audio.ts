export type BoardSoundKind = "move" | "capture" | "check" | "start" | "end";

let audioContext: AudioContext | null = null;

function getAudioContext(): AudioContext | null {
  if (typeof window === "undefined") return null;
  if (audioContext) return audioContext;
  const ctor =
    window.AudioContext ??
    (
      window as unknown as {
        webkitAudioContext?: typeof AudioContext;
      }
    ).webkitAudioContext;
  if (!ctor) return null;
  try {
    audioContext = new ctor();
  } catch {
    audioContext = null;
  }
  return audioContext;
}

function tone(
  ctx: AudioContext,
  freq: number,
  startOffset: number,
  duration: number,
  type: OscillatorType,
  volume: number,
  endFreq?: number,
): void {
  const oscillator = ctx.createOscillator();
  const gain = ctx.createGain();
  const start = ctx.currentTime + startOffset;
  oscillator.type = type;
  oscillator.frequency.setValueAtTime(freq, start);
  if (endFreq !== undefined) {
    oscillator.frequency.exponentialRampToValueAtTime(
      Math.max(20, endFreq),
      start + duration,
    );
  }
  gain.gain.setValueAtTime(0.0001, start);
  gain.gain.exponentialRampToValueAtTime(volume, start + 0.012);
  gain.gain.exponentialRampToValueAtTime(0.0001, start + duration);
  oscillator.connect(gain);
  gain.connect(ctx.destination);
  oscillator.start(start);
  oscillator.stop(start + duration + 0.02);
}

export function playBoardSound(kind: BoardSoundKind, enabled: boolean): void {
  if (!enabled) return;
  const ctx = getAudioContext();
  if (!ctx) return;
  try {
    if (ctx.state === "suspended") void ctx.resume();
    if (kind === "move") {
      tone(ctx, 340, 0, 0.075, "triangle", 0.11, 170);
      tone(ctx, 620, 0.004, 0.045, "sine", 0.045, 430);
    } else if (kind === "capture") {
      tone(ctx, 190, 0, 0.11, "sawtooth", 0.09, 90);
      tone(ctx, 420, 0.01, 0.08, "square", 0.055, 220);
    } else if (kind === "check") {
      tone(ctx, 880, 0, 0.09, "sine", 0.1, 990);
      tone(ctx, 1175, 0.1, 0.12, "sine", 0.1, 1318);
    } else if (kind === "start") {
      tone(ctx, 523, 0, 0.1, "sine", 0.07);
      tone(ctx, 659, 0.09, 0.13, "sine", 0.07);
    } else if (kind === "end") {
      tone(ctx, 523, 0, 0.18, "sine", 0.08);
      tone(ctx, 659, 0.06, 0.2, "sine", 0.075);
      tone(ctx, 784, 0.12, 0.26, "sine", 0.07);
    }
  } catch {
    // Audio is best-effort (headless/browser policy may block it).
  }
}

export function announceBoardMove(text: string, enabled: boolean): void {
  if (!enabled || !text.trim()) return;
  if (typeof window === "undefined" || !("speechSynthesis" in window)) return;
  if (typeof SpeechSynthesisUtterance === "undefined") return;
  try {
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = "zh-CN";
    utterance.rate = 1.04;
    utterance.pitch = 1.0;
    utterance.volume = 0.9;
    window.speechSynthesis.speak(utterance);
  } catch {
    // Speech synthesis is optional and may be unavailable.
  }
}

import bundledMessages from "../../data/lang/zh-Hans.json";

type MessageTree = Record<string, unknown>;

let messages: MessageTree = bundledMessages as MessageTree;
let fallbackMessages: MessageTree = bundledMessages as MessageTree;

function mergeMessages(base: MessageTree, override: MessageTree): MessageTree {
  const result: MessageTree = { ...base };
  for (const [key, value] of Object.entries(override)) {
    if (
      value &&
      typeof value === "object" &&
      !Array.isArray(value) &&
      result[key] &&
      typeof result[key] === "object" &&
      !Array.isArray(result[key])
    ) {
      result[key] = mergeMessages(
        result[key] as MessageTree,
        value as MessageTree,
      );
    } else {
      result[key] = value;
    }
  }
  return result;
}

function lookup(tree: MessageTree, key: string): unknown {
  let current: unknown = tree;
  for (const part of key.split(".")) {
    if (!current || typeof current !== "object") return undefined;
    current = (current as MessageTree)[part];
  }
  return current;
}

function interpolate(
  template: string,
  params?: Record<string, string | number | null | undefined>,
): string {
  if (!params) return template;
  return template.replace(/\{(\w+)\}/g, (match, name: string) => {
    const value = params[name];
    return value === undefined || value === null ? match : String(value);
  });
}

function escapeHtmlText(value: string): string {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

/**
 * Load editable translations from ``data/lang/<locale>.json`` served by the
 * logic layer.  The bundled zh-Hans catalogue is always used as fallback so a
 * missing/corrupt language file never leaves an empty UI.
 */
export async function initI18n(): Promise<void> {
  try {
    const response = await fetch("/lang/zh-Hans.json", { cache: "no-store" });
    if (!response.ok) return;
    const payload: unknown = await response.json();
    if (payload && typeof payload === "object" && !Array.isArray(payload)) {
      messages = mergeMessages(fallbackMessages, payload as MessageTree);
    }
  } catch {
    // Keep the bundled catalogue when the backend/language file is unavailable.
  }
}

export function t(
  key: string,
  params?: Record<string, string | number | null | undefined>,
): string {
  const value = lookup(messages, key);
  if (typeof value === "string") return interpolate(value, params);
  const fallback = lookup(fallbackMessages, key);
  if (typeof fallback === "string") return interpolate(fallback, params);
  return key;
}

export function hasTranslation(key: string): boolean {
  return typeof lookup(messages, key) === "string";
}

/** Translate and escape a plain-text string for insertion into HTML. */
export function th(
  key: string,
  params?: Record<string, string | number | null | undefined>,
): string {
  return escapeHtmlText(t(key, params));
}

export function currentLocale(): string {
  const locale = lookup(messages, "locale");
  return typeof locale === "string" ? locale : "zh-Hans";
}

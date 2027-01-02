import bundledMessages from "../../data/lang/zh-Hans.json";

type MessageTree = Record<string, unknown>;

export interface LanguageOption {
  value: string;
  label: string;
}

/** Keep this list in sync with the files under `data/lang/`. */
export const AVAILABLE_LANGUAGES: LanguageOption[] = [
  { value: "zh-Hans", label: "简体中文" },
  { value: "zh-Hant", label: "繁體中文" },
  { value: "en", label: "English" },
  { value: "ja", label: "日本語" },
  { value: "ko", label: "한국어" },
  { value: "fr", label: "Français" },
  { value: "de", label: "Deutsch" },
  { value: "es", label: "Español" },
  { value: "pt", label: "Português" },
  { value: "ru", label: "Русский" },
  { value: "it", label: "Italiano" },
  { value: "ar", label: "العربية" },
  { value: "hi", label: "हिन्दी" },
  { value: "th", label: "ไทย" },
  { value: "vi", label: "Tiếng Việt" },
  { value: "id", label: "Bahasa Indonesia" },
  { value: "tr", label: "Türkçe" },
];

const UI_LANGUAGE_KEY = "mss.uiLanguage";
const DEFAULT_LOCALE = "zh-Hans";

let fallbackMessages: MessageTree = bundledMessages as MessageTree;
let baseMessages: MessageTree = bundledMessages as MessageTree;
let messages: MessageTree = bundledMessages as MessageTree;
let activeLocale = DEFAULT_LOCALE;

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

function normalizeLocale(locale: string | null | undefined): string {
  const code = String(locale ?? "").trim();
  if (AVAILABLE_LANGUAGES.some((item) => item.value === code)) return code;
  return DEFAULT_LOCALE;
}

async function fetchCatalogue(locale: string): Promise<MessageTree | null> {
  try {
    const response = await fetch(`/lang/${encodeURIComponent(locale)}.json`, {
      cache: "no-store",
    });
    if (!response.ok) return null;
    const payload: unknown = await response.json();
    if (payload && typeof payload === "object" && !Array.isArray(payload)) {
      return payload as MessageTree;
    }
  } catch {
    // Missing/failed language files fall back to the bundled Chinese catalogue.
  }
  return null;
}

async function applyLocale(locale: string): Promise<void> {
  const normalized = normalizeLocale(locale);
  if (normalized === DEFAULT_LOCALE) {
    messages = baseMessages;
    activeLocale = DEFAULT_LOCALE;
  } else {
    const target = await fetchCatalogue(normalized);
    if (target) {
      messages = mergeMessages(baseMessages, target);
      activeLocale = normalized;
    } else {
      messages = baseMessages;
      activeLocale = DEFAULT_LOCALE;
    }
  }
  try {
    document.documentElement.lang = activeLocale;
  } catch {
    // document is unavailable in non-browser contexts.
  }
}

/**
 * Load the editable zh-Hans catalogue as the base, then apply the saved or
 * requested locale from `GET /lang/<locale>.json`. The bundled zh-Hans file is
 * always kept as a fallback so a missing translation never breaks the UI.
 */
export async function initI18n(): Promise<void> {
  const zh = await fetchCatalogue(DEFAULT_LOCALE);
  if (zh) baseMessages = mergeMessages(fallbackMessages, zh);
  let stored: string | null = null;
  try {
    stored = window.localStorage.getItem(UI_LANGUAGE_KEY);
  } catch {
    // ignore storage errors
  }
  await applyLocale(normalizeLocale(stored));
}

export async function setLocale(locale: string): Promise<void> {
  await applyLocale(locale);
}

export function saveLocalePreference(locale: string): void {
  try {
    window.localStorage.setItem(UI_LANGUAGE_KEY, normalizeLocale(locale));
  } catch {
    // ignore storage errors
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
  return activeLocale;
}

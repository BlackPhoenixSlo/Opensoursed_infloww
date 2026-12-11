"use client";


import { useCallback, useSyncExternalStore } from "react";

import { usePrincipalId } from "@/hooks/useEmployeeKey";
import type { FanId } from "@/lib/fanId";
import { createStoredValue, readStorage, subscribeToStorage } from "@/lib/storageSync";

export const LANGUAGES: { code: string; name: string }[] = [
  { code: "ar", name: "Arabic" }, { code: "bg", name: "Bulgarian" }, { code: "zh", name: "Chinese" },
  { code: "hr", name: "Croatian" }, { code: "cs", name: "Czech" },
  { code: "da", name: "Danish" }, { code: "nl", name: "Dutch" }, { code: "en", name: "English" },
  { code: "fi", name: "Finnish" }, { code: "fr", name: "French" }, { code: "de", name: "German" },
  { code: "el", name: "Greek" }, { code: "he", name: "Hebrew" }, { code: "hi", name: "Hindi" },
  { code: "hu", name: "Hungarian" }, { code: "id", name: "Indonesian" }, { code: "it", name: "Italian" },
  { code: "ja", name: "Japanese" }, { code: "ko", name: "Korean" }, { code: "ms", name: "Malay" },
  { code: "no", name: "Norwegian" }, { code: "pl", name: "Polish" }, { code: "pt", name: "Portuguese" },
  { code: "ro", name: "Romanian" }, { code: "ru", name: "Russian" }, { code: "sr", name: "Serbian" },
  { code: "sk", name: "Slovak" }, { code: "sl", name: "Slovenian" }, { code: "es", name: "Spanish" },
  { code: "sv", name: "Swedish" }, { code: "tl", name: "Tagalog" }, { code: "th", name: "Thai" },
  { code: "tr", name: "Turkish" }, { code: "uk", name: "Ukrainian" }, { code: "vi", name: "Vietnamese" },
];

const EVENT = "mp-fan-language-change";
const subscribe = subscribeToStorage(EVENT);

export const fanLanguageKey = (accountId: string, fanId: FanId) => `mp:fan-lang:${accountId}:${fanId}`;

function read(accountId: string | null, fanId: FanId | null): string | null {
  if (!accountId || fanId == null || typeof window === "undefined") return null;
  try {
    return window.localStorage.getItem(fanLanguageKey(accountId, fanId));
  } catch {
    return null;
  }
}

export function useFanLanguage(
  accountId: string | null, fanId: FanId | null,
): [string | null, (code: string | null) => void] {
  const code = useSyncExternalStore(subscribe, () => read(accountId, fanId), () => null);
  const set = useCallback((next: string | null) => {
    if (!accountId || fanId == null) return;
    try {
      if (next) window.localStorage.setItem(fanLanguageKey(accountId, fanId), next);
      else window.localStorage.removeItem(fanLanguageKey(accountId, fanId));
    } catch {
      return;
    }
    window.dispatchEvent(new Event(EVENT));
  }, [accountId, fanId]);
  return [code, set];
}

export function languageName(code: string): string {
  return LANGUAGES.find((l) => l.code === code)?.name ?? code.toUpperCase();
}

export const DETECT_LAST = 10;
const DETECT_MIN = 2;

export function detectFanLanguage(textsOldestFirst: ReadonlyArray<{ inbound: boolean; text: string; lang?: string | null }>): string | null {
  const counts = new Map<string, number>();
  const distinct = new Set<string>();
  let seen = 0;
  let translated = 0;
  let latestLanguage: string | null = null;
  for (let i = textsOldestFirst.length - 1; i >= 0 && seen < DETECT_LAST; i--) {
    const it = textsOldestFirst[i];
    if (!it.inbound) continue;
    seen++;
    const text = it.text.normalize("NFKC").trim().replace(/\s+/g, " ").toLowerCase();
    if (!text) continue;
    if (it.lang === undefined) return null;
    if (it.lang && it.lang !== "und") latestLanguage ??= it.lang;
    if (distinct.has(text)) continue;
    distinct.add(text);
    if (!it.lang || it.lang === "und") continue;
    translated++;
    counts.set(it.lang, (counts.get(it.lang) ?? 0) + 1);
  }
  if (translated < DETECT_MIN) return null;
  for (const [lang, n] of counts) {
    if (n * 2 > translated) return lang === latestLanguage && lang !== "en" ? lang : null;
  }
  return null;
}

type Detected = { inbound: boolean; text: string; lang?: string | null };

function isLongText(text: string): boolean {
  const words = text.trim().split(/\s+/).filter(Boolean).length;
  const letters = text.match(/\p{L}/gu)?.length ?? 0;
  return words >= 2 && letters >= 8;
}

export function longTextLanguage(textsOldestFirst: ReadonlyArray<Detected>): string | undefined {
  const counts = new Map<string, number>();
  const distinct = new Set<string>();
  let seen = 0;
  let voted = 0;
  for (let i = textsOldestFirst.length - 1; i >= 0 && seen < DETECT_LAST; i--) {
    const it = textsOldestFirst[i];
    if (!it.inbound) continue;
    seen++;
    const text = it.text.normalize("NFKC").trim().replace(/\s+/g, " ").toLowerCase();
    if (!isLongText(text)) continue;
    if (it.lang === undefined) return undefined;
    if (!it.lang || it.lang === "und" || distinct.has(text)) continue;
    distinct.add(text);
    voted++;
    counts.set(it.lang, (counts.get(it.lang) ?? 0) + 1);
  }
  if (voted < DETECT_MIN) return undefined;
  for (const [lang, n] of counts) if (n * 2 > voted) return lang;
  return undefined;
}

export function stickyFanLanguage(
  remembered: string | null, textsOldestFirst: ReadonlyArray<Detected>,
): { language: string | null; remember: string | undefined } {
  const remember = longTextLanguage(textsOldestFirst);
  return { language: remember ?? remembered ?? detectFanLanguage(textsOldestFirst), remember };
}

export const REMEMBERED_FAN_LANGUAGES_KEY = "mp:fan-lang-auto";
export const REMEMBERED_FAN_LANGUAGES_CAP = 500;
type RememberedFanLanguages = Readonly<Record<string, string>>;

export const fanSlot = (accountId: string, fanId: FanId) => `${accountId}:${fanId}`;

export function decodeRememberedFanLanguages(raw: string | null): RememberedFanLanguages {
  try {
    const parsed: unknown = raw ? JSON.parse(raw) : null;
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
      return Object.fromEntries(Object.entries(parsed).filter(([, code]) => typeof code === "string"));
    }
  } catch {
    return {};
  }
  return {};
}

export function rememberFanLanguage(
  map: RememberedFanLanguages, slot: string, code: string, cap = REMEMBERED_FAN_LANGUAGES_CAP,
): RememberedFanLanguages {
  const entries = Object.entries(map).filter(([k]) => k !== slot);
  entries.push([slot, code]);
  return Object.fromEntries(entries.slice(-cap));
}

const rememberedFanLanguages = createStoredValue<RememberedFanLanguages>(
  REMEMBERED_FAN_LANGUAGES_KEY,
  "mp-fan-language-auto-change",
  {},
  decodeRememberedFanLanguages,
  (map) => (Object.keys(map).length ? JSON.stringify(map) : null),
);

export function useRememberedFanLanguage(
  accountId: string | null, fanId: FanId | null,
): [string | null, (code: string) => void] {
  const [map, setMap] = rememberedFanLanguages.use();
  const slot = accountId && fanId != null ? fanSlot(accountId, fanId) : null;
  const remember = useCallback((code: string) => {
    if (slot) setMap(rememberFanLanguage(rememberedFanLanguages.read(), slot, code));
  }, [slot, setMap]);
  return [slot ? map[slot] ?? null : null, remember];
}

const UNSEEN_LANGUAGE = "\u0000";

export function detectionFailed(
  textsOldestFirst: ReadonlyArray<{ inbound: boolean; text: string; lang: string | null; failed: boolean }>,
): boolean {
  if (!textsOldestFirst.some((it) => it.inbound && it.failed)) return false;
  const guesses = new Set<string | null>([null, "en", UNSEEN_LANGUAGE]);
  for (const it of textsOldestFirst) if (it.inbound && it.lang) guesses.add(it.lang);
  const outcomes = new Set([...guesses].map((guess) => detectFanLanguage(
    textsOldestFirst.map((it) => (it.failed ? { ...it, lang: guess } : it)),
  )));
  return outcomes.size > 1;
}

const SEND_EVENT = "mp-send-translated-change";
const subscribeSend = subscribeToStorage(SEND_EVENT);

export const sendTranslatedKey = (principalId: string, accountId: string) => `mp:send-translated:${principalId}:${accountId}`;

export function useSendTranslated(accountId: string | null): [boolean, (on: boolean) => void] {
  const principalId = usePrincipalId();
  const key = accountId ? sendTranslatedKey(principalId, accountId) : null;
  const on = useSyncExternalStore(subscribeSend, () => {
    try {
      return readStorage(key) !== "0";
    } catch {
      return true;
    }
  }, () => true);
  const set = useCallback((next: boolean) => {
    if (!key) return;
    try {
      if (next) window.localStorage.removeItem(key);
      else window.localStorage.setItem(key, "0");
    } catch {
      return;
    }
    window.dispatchEvent(new Event(SEND_EVENT));
  }, [key]);
  return [on, set];
}

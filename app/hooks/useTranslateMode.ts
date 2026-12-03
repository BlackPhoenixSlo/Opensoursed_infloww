"use client";


import { useTranslationAllowed } from "@/lib/appliedSettings";
import { LANGUAGES } from "@/lib/fanLanguage";
import { createStoredFlag, createStoredValue } from "@/lib/storageSync";

const STORAGE_KEY = "chatterly:translate-en";
const EVENT = "chatterly-translate-mode-change";

export const { read: readTranslateMode, use: useTranslateMode } = createStoredFlag(STORAGE_KEY, EVENT, false);

export const DEFAULT_TRANSLATE_TARGET = "en";

export const { read: readTranslateTarget, use: useTranslateTarget } = createStoredValue<string>(
  "chatterly:translate-target",
  "chatterly-translate-target-change",
  DEFAULT_TRANSLATE_TARGET,
  (raw) => (raw && LANGUAGES.some((l) => l.code === raw) ? raw : DEFAULT_TRANSLATE_TARGET),
  (v) => (v === DEFAULT_TRANSLATE_TARGET ? null : v),
);

export const { read: readHideOriginal, use: useHideOriginal } = createStoredFlag(
  "chatterly:translate-hide-original", "chatterly-translate-hide-original-change", false,
);

export function useEffectiveTranslateMode(accountId: string | null): {
  on: boolean;
  allowed: boolean;
  locked: boolean;
  setStored: (next: boolean) => void;
} {
  const [stored, setStored] = useTranslateMode();
  const gate = useTranslationAllowed(accountId);
  const allowed = gate === true;
  return { on: stored && allowed, allowed, locked: !allowed, setStored };
}

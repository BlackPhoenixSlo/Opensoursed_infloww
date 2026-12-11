"use client";


import { usePrincipalId } from "@/hooks/useEmployeeKey";
import { useTranslationGate } from "@/lib/appliedSettings";
import { LANGUAGES } from "@/lib/fanLanguage";
import { createStoredFlag, createStoredValue } from "@/lib/storageSync";

const STORAGE_KEY = "chatterly:translate-en";
const EVENT = "chatterly-translate-mode-change";

export const { read: readTranslateMode, use: useTranslateMode } = createStoredFlag(STORAGE_KEY, EVENT, false);

export const DEFAULT_TRANSLATE_TARGET = "en";

function makeReadingPrefs(principalId: string) {
  return {
    target: createStoredValue<string>(
      `mp:translate-target:${principalId}`,
      "chatterly-translate-target-change",
      DEFAULT_TRANSLATE_TARGET,
      (raw) => (raw && LANGUAGES.some((l) => l.code === raw) ? raw : DEFAULT_TRANSLATE_TARGET),
      (value) => (value === DEFAULT_TRANSLATE_TARGET ? null : value),
    ),
    hideOriginal: createStoredFlag(
      `mp:translate-hide-original:${principalId}`, "chatterly-translate-hide-original-change", false,
    ),
  };
}

const readingPrefs = new Map<string, ReturnType<typeof makeReadingPrefs>>();

function useReadingPrefs() {
  const principalId = usePrincipalId();
  let prefs = readingPrefs.get(principalId);
  if (!prefs) readingPrefs.set(principalId, (prefs = makeReadingPrefs(principalId)));
  return prefs;
}

export function useTranslateTarget() {
  const { target: { use: useStoredTarget } } = useReadingPrefs();
  return useStoredTarget();
}

export function useHideOriginal() {
  const { hideOriginal: { use: useStoredHideOriginal } } = useReadingPrefs();
  return useStoredHideOriginal();
}

export function useEffectiveTranslateMode(accountId: string | null): {
  on: boolean;
  allowed: boolean;
  manual: boolean;
  locked: boolean;
  setStored: (next: boolean) => void;
} {
  const [stored, setStored] = useTranslateMode();
  const { auto: allowed, manual } = useTranslationGate(accountId);
  return { on: stored && allowed, allowed, manual, locked: !allowed, setStored };
}

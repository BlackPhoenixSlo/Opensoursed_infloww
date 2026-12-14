"use client";

import { useCallback, useEffect, useMemo } from "react";

import { noteStorageRead, registerOpenFan, trimStoragePrefix } from "@/lib/boundedStoragePrefix";
import { type FanId } from "@/lib/fanId";
import { createKeyedStorage } from "@/lib/storageSync";

export interface ScriptCursor {
  scriptId: string;
  step: number;
}

const SCRIPT_CURSOR_EVENT = "chatterly-script-cursor-change";
const SCRIPT_CURSOR_PREFIX = "chatterly:scriptCursor:";
export const SCRIPT_CURSOR_CAP = 200;
const scriptCursorStore = createKeyedStorage(SCRIPT_CURSOR_EVENT);

const scriptCursorKey = (accountId: string | null, fanId: FanId | null) =>
  accountId && fanId != null ? `${SCRIPT_CURSOR_PREFIX}${accountId}:${fanId}` : null;

function parseScriptCursor(raw: string | null): ScriptCursor | null {
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as ScriptCursor;
    return parsed && typeof parsed.scriptId === "string" && typeof parsed.step === "number" ? parsed : null;
  } catch {
    return null;
  }
}

export const readScriptCursorFor = (accountId: string | null, fanId: FanId | null) => {
  const key = scriptCursorKey(accountId, fanId);
  const raw = scriptCursorStore.read(key);
  const parsed = parseScriptCursor(raw);
  if (parsed && key) noteStorageRead(SCRIPT_CURSOR_PREFIX, key);
  return parsed;
};

export function useScriptCursor(
  accountId: string | null,
  fanId: FanId | null,
): [ScriptCursor | null, (next: ScriptCursor | null) => void] {
  useEffect(() => registerOpenFan(accountId, fanId), [accountId, fanId]);
  const storageKey = useMemo(() => scriptCursorKey(accountId, fanId), [accountId, fanId]);
  const raw = scriptCursorStore.useRaw(storageKey);
  const cursor = useMemo(() => parseScriptCursor(raw), [raw]);
  useEffect(() => {
    if (cursor && storageKey) noteStorageRead(SCRIPT_CURSOR_PREFIX, storageKey);
  }, [cursor, storageKey]);
  const save = useCallback(
    (next: ScriptCursor | null) => {
      if (!storageKey) return;
      scriptCursorStore.write(storageKey, next ? JSON.stringify(next) : null);
      if (next) trimStoragePrefix(SCRIPT_CURSOR_PREFIX, storageKey, SCRIPT_CURSOR_CAP);
    },
    [storageKey],
  );
  return [cursor, save];
}

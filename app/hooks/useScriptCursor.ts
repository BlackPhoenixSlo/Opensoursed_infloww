"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

import { type FanId } from "@/lib/fanId";

export interface ScriptCursor {
  scriptId: string;
  step: number;
}

const scriptCursorKey = (accountId: string | null, fanId: FanId | null) =>
  accountId && fanId != null ? `chatterly:scriptCursor:${accountId}:${fanId}` : null;

function readScriptCursor(key: string | null): ScriptCursor | null {
  if (!key || typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(key);
    const parsed = raw ? (JSON.parse(raw) as ScriptCursor) : null;
    return parsed && typeof parsed.scriptId === "string" && typeof parsed.step === "number" ? parsed : null;
  } catch {
    return null;
  }
}

export const readScriptCursorFor = (accountId: string | null, fanId: FanId | null) =>
  readScriptCursor(scriptCursorKey(accountId, fanId));

export function useScriptCursor(
  accountId: string | null,
  fanId: FanId | null,
): [ScriptCursor | null, (next: ScriptCursor | null) => void] {
  const storageKey = useMemo(() => scriptCursorKey(accountId, fanId), [accountId, fanId]);
  const [cursor, setCursor] = useState<ScriptCursor | null>(null);
  useEffect(() => {
    setCursor(readScriptCursor(storageKey));
  }, [storageKey]);
  const save = useCallback(
    (next: ScriptCursor | null) => {
      setCursor(next);
      if (!storageKey || typeof window === "undefined") return;
      try {
        if (next) window.localStorage.setItem(storageKey, JSON.stringify(next));
        else window.localStorage.removeItem(storageKey);
      } catch {
      }
    },
    [storageKey],
  );
  return [cursor, save];
}

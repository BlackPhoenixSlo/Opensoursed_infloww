"use client";


import { useEffect, useSyncExternalStore } from "react";

import type { FanId } from "@/lib/fanId";
import { relay } from "@/lib/relay";

export interface BubbleTranslation {
  text: string;
  lang: string;
}

const CHUNK = 40;
export const FAILED_RETRY_MS = 60_000;

function makeScope() {
  const cache = new Map<string, BubbleTranslation | null>();
  const failedAt = new Map<string, number>();
  const inFlight = new Set<string>();
  const listeners = new Set<() => void>();
  let version = 0;
  return {
    cache, failedAt, inFlight,
    snapshot: () => version,
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => { listeners.delete(listener); };
    },
    notify() {
      version++;
      listeners.forEach((listener) => listener());
    },
  };
}

const subscribeDisabled = () => () => {};

const scopes = new Map<string, ReturnType<typeof makeScope>>();

function scopeFor(key: string) {
  let scope = scopes.get(key);
  if (!scope) scopes.set(key, (scope = makeScope()));
  return scope;
}

function scopeKey(accountId: string | null, hint: string | null, fanId: FanId | null, target: string) {
  return hint ? JSON.stringify([target, hint]) : JSON.stringify([target, accountId, fanId == null ? null : String(fanId)]);
}

export function retryTranslation(
  text: string, accountId: string | null, hint: string | null, fanId: FanId | null, target: string,
) {
  const scope = scopes.get(scopeKey(accountId, hint, fanId, target));
  if (!scope || scope.cache.get(text) !== null) return;
  scope.cache.delete(text);
  scope.failedAt.delete(text);
  scope.notify();
}

export function resetTranslationsForTests() {
  scopes.clear();
}

export function useTranslations(
  texts: string[],
  enabled: boolean,
  accountId: string | null,
  hint: string | null,
  fanId: FanId | null,
  target: string,
): Map<string, BubbleTranslation | null> {
  const scope = scopeFor(scopeKey(accountId, hint, fanId, target));
  const { cache, failedAt, inFlight } = scope;
  const version = useSyncExternalStore(enabled ? scope.subscribe : subscribeDisabled, scope.snapshot, scope.snapshot);

  useEffect(() => {
    if (!enabled) return;
    const now = Date.now();
    const chunk = Array.from(new Set(texts)).filter(
      (t) => t && !inFlight.has(t)
        && (!cache.has(t) || (cache.get(t) === null && now - (failedAt.get(t) ?? 0) >= FAILED_RETRY_MS)),
    ).slice(0, CHUNK);
    if (!chunk.length) return;
    chunk.forEach((t) => inFlight.add(t));
    void (async () => {
      let results: Array<BubbleTranslation | null> = [];
      try {
        const response = await relay.post<{ results: Array<BubbleTranslation | null> }>(
          "/admin/translate",
          hint ? { texts: chunk, target, hint } : { texts: chunk, target },
          { accountId },
        );
        results = response?.results ?? [];
      } catch {
        results = [];
      }
      const at = Date.now();
      chunk.forEach((t, j) => {
        inFlight.delete(t);
        const result = results[j] ?? null;
        cache.set(t, result);
        if (result) failedAt.delete(t);
        else failedAt.set(t, at);
      });
      scope.notify();
    })();
  }, [texts, enabled, accountId, hint, cache, failedAt, inFlight, scope, target, version]);

  return cache;
}

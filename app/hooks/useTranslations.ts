"use client";


import { useEffect, useSyncExternalStore } from "react";

import type { FanId } from "@/lib/fanId";
import { registerIdentityReset } from "@/lib/identityReset";
import { relay } from "@/lib/relay";

export interface BubbleTranslation {
  text: string;
  lang: string;
}

const CHUNK = 40;
export const FAILED_RETRY_MS = 60_000;
export const MAX_TRANSLATION_SCOPES = 50;
export const MAX_TRANSLATIONS_PER_SCOPE = 200;

function makeScope() {
  const cache = new Map<string, BubbleTranslation | null>();
  const failedAt = new Map<string, number>();
  const inFlight = new Set<string>();
  const wanted = new Map<string, number>();
  const listeners = new Set<() => void>();
  let version = 0;
  return {
    cache, failedAt, inFlight, wanted, listeners,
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

type Scope = ReturnType<typeof makeScope>;

const scopes = new Map<string, Scope>();

function scopeFor(key: string) {
  let scope = scopes.get(key);
  if (scope) scopes.delete(key);
  else {
    if (scopes.size >= MAX_TRANSLATION_SCOPES) {
      for (const [old, s] of scopes) {
        if (!s.listeners.size) {
          scopes.delete(old);
          break;
        }
      }
    }
    scope = makeScope();
  }
  scopes.set(key, scope);
  return scope;
}

function trimUnshown(scope: Scope) {
  for (const text of scope.cache.keys()) {
    if (scope.cache.size <= MAX_TRANSLATIONS_PER_SCOPE) return;
    if (scope.wanted.has(text)) continue;
    scope.cache.delete(text);
    scope.failedAt.delete(text);
  }
}

registerIdentityReset(() => scopes.clear());

function scopeKey(accountId: string | null, hint: string | null, fanId: FanId | null, target: string, manual: boolean) {
  return JSON.stringify([target, accountId, manual, hint, hint || fanId == null ? null : String(fanId)]);
}

export function retryTranslation(
  text: string, accountId: string | null, hint: string | null, fanId: FanId | null, target: string, manual = false,
) {
  const scope = scopes.get(scopeKey(accountId, hint, fanId, target, manual));
  if (!scope || scope.cache.get(text) !== null) return;
  scope.cache.delete(text);
  scope.failedAt.delete(text);
  scope.notify();
}

export function resetTranslationsForTests() {
  scopes.clear();
}

export function translationScopeCountForTests() {
  return scopes.size;
}

const EMPTY_TRANSLATIONS = new Map<string, BubbleTranslation | null>();
const emptySnapshot = () => 0;

export function useTranslations(
  texts: string[],
  enabled: boolean,
  accountId: string | null,
  hint: string | null,
  fanId: FanId | null,
  target: string,
  manual = false,
): Map<string, BubbleTranslation | null> {
  const scope = enabled ? scopeFor(scopeKey(accountId, hint, fanId, target, manual)) : null;
  const cache = scope?.cache ?? EMPTY_TRANSLATIONS;
  const failedAt = scope?.failedAt;
  const inFlight = scope?.inFlight;
  const version = useSyncExternalStore(
    scope ? scope.subscribe : subscribeDisabled,
    scope ? scope.snapshot : emptySnapshot,
    scope ? scope.snapshot : emptySnapshot,
  );

  useEffect(() => {
    if (!enabled || !scope) return;
    const held = new Set(texts);
    held.forEach((t) => scope.wanted.set(t, (scope.wanted.get(t) ?? 0) + 1));
    return () => held.forEach((t) => {
      const n = (scope.wanted.get(t) ?? 1) - 1;
      if (n > 0) scope.wanted.set(t, n);
      else scope.wanted.delete(t);
    });
  }, [texts, enabled, scope]);

  useEffect(() => {
    if (!enabled || !scope || !failedAt || !inFlight) return;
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
          { texts: chunk, target, ...(hint ? { hint } : {}), ...(manual ? { manual } : {}) },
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
      trimUnshown(scope);
      scope.notify();
    })();
  }, [texts, enabled, accountId, hint, cache, failedAt, inFlight, scope, target, version, manual]);

  return cache;
}

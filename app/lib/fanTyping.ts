"use client";


import { useCallback, useSyncExternalStore } from "react";

import { eventBus, type EventEnvelope } from "@/lib/events";
import { scheduleStoreNotify } from "@/lib/frameNotify";
import type { FanId } from "@/lib/fanId";

// Infloww's 4 s typing timeout + 1 s slack, so ~3 s relay pushes keep it on without flicker; the OF frame behind the push is not seen live yet
export const TYPING_MS = 5_000;

const MAX_UNTIL_ENTRIES = 128;

const until = new Map<string, number>();
const timers = new Map<string, ReturnType<typeof setTimeout>>();
const listeners = new Map<string, Set<() => void>>();
let attached = false;

const keyOf = (accountId: string, fanId: FanId | string | number) => `${accountId}:${fanId}`;
const notify = (key: string) => { listeners.get(key)?.forEach((fn) => scheduleStoreNotify(fn)); };
const isOn = (key: string) => (until.get(key) ?? 0) > Date.now();

function armTimer(key: string, ms: number): void {
  clearTimeout(timers.get(key));
  timers.set(key, setTimeout(() => {
    timers.delete(key);
    until.delete(key);
    notify(key);
  }, ms));
}

function pruneUntil(now: number): void {
  if (until.size <= MAX_UNTIL_ENTRIES) return;
  for (const [k, exp] of until) {
    if (exp <= now && !listeners.get(k)?.size) until.delete(k);
  }
  if (until.size <= MAX_UNTIL_ENTRIES) return;
  for (const k of until.keys()) {
    if (listeners.get(k)?.size) continue;
    until.delete(k);
    if (until.size <= MAX_UNTIL_ENTRIES) break;
  }
}

function setTyping(key: string, on: boolean): void {
  clearTimeout(timers.get(key));
  timers.delete(key);
  if (!on) {
    if (until.delete(key)) notify(key);
    return;
  }
  const now = Date.now();
  const was = (until.get(key) ?? 0) > now;
  until.delete(key);
  until.set(key, now + TYPING_MS);
  if (listeners.get(key)?.size) {
    armTimer(key, TYPING_MS);
    if (!was) notify(key);
  } else {
    pruneUntil(now);
  }
}

export function applyTypingEvent(e: EventEnvelope, type: string): void {
  const accountId = e.__account_id;
  if (typeof accountId !== "string") return;
  if (type === "chat_typing") {
    const fanId = (e.chat_typing as { fan_id?: unknown } | undefined)?.fan_id;
    if (typeof fanId === "number" || typeof fanId === "string") setTyping(keyOf(accountId, fanId), true);
  } else {
    const fromId = (e.api2_chat_message as { fromUser?: { id?: unknown } } | undefined)?.fromUser?.id;
    if (typeof fromId === "number" || typeof fromId === "string") setTyping(keyOf(accountId, fromId), false);
  }
}

export function subscribeFanTyping(accountId: string, fanId: FanId, fn: () => void): () => void {
  if (!attached) {
    attached = true;
    eventBus.on("chat_typing", applyTypingEvent);
    eventBus.on("api2_chat_message", applyTypingEvent);
  }
  const key = keyOf(accountId, fanId);
  const set = listeners.get(key) ?? new Set();
  listeners.set(key, set);
  set.add(fn);
  const rem = (until.get(key) ?? 0) - Date.now();
  if (rem > 0 && !timers.has(key)) armTimer(key, rem);
  return () => {
    set.delete(fn);
    if (!set.size && listeners.get(key) === set) {
      listeners.delete(key);
      clearTimeout(timers.get(key));
      timers.delete(key);
    }
  };
}

const noop = () => {};

export function useFanTyping(accountId: string | null | undefined, fanId: FanId | null | undefined): boolean {
  const subscribe = useCallback(
    (fn: () => void) => (accountId && fanId != null ? subscribeFanTyping(accountId, fanId, fn) : noop),
    [accountId, fanId],
  );
  return useSyncExternalStore(subscribe, () => !!accountId && fanId != null && isOn(keyOf(accountId, fanId)), () => false);
}

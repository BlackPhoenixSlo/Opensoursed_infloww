"use client";


import { useCallback, useSyncExternalStore } from "react";

import { eventBus, type EventEnvelope } from "@/lib/events";
import type { FanId } from "@/lib/fanId";

// Infloww's 4 s typing timeout + 1 s slack, so ~3 s relay pushes keep it on without flicker; the OF frame behind the push is not seen live yet
export const TYPING_MS = 5_000;

const until = new Map<string, number>();
const timers = new Map<string, ReturnType<typeof setTimeout>>();
const listeners = new Map<string, Set<() => void>>();
let attached = false;

const keyOf = (accountId: string, fanId: FanId | string | number) => `${accountId}:${fanId}`;
const notify = (key: string) => { listeners.get(key)?.forEach((fn) => fn()); };
const isOn = (key: string) => (until.get(key) ?? 0) > Date.now();

function setTyping(key: string, on: boolean): void {
  clearTimeout(timers.get(key));
  timers.delete(key);
  if (!on) {
    if (until.delete(key)) notify(key);
    return;
  }
  const was = isOn(key);
  until.set(key, Date.now() + TYPING_MS);
  timers.set(key, setTimeout(() => {
    timers.delete(key);
    until.delete(key);
    notify(key);
  }, TYPING_MS));
  if (!was) notify(key);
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
  return () => {
    set.delete(fn);
    if (!set.size && listeners.get(key) === set) listeners.delete(key);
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

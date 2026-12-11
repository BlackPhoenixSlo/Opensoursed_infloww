"use client";

import { createContext, useContext, useSyncExternalStore } from "react";

export interface AssistantSlot<T = unknown> {
  publish: (value: T | null) => void;
  subscribe: (fn: () => void) => () => void;
  getSnapshot: () => T | null;
}

export function createAssistantSlot<T = unknown>(): AssistantSlot<T> {
  let current: T | null = null;
  const listeners = new Set<() => void>();
  return {
    publish(value) {
      if (Object.is(current, value)) return;
      current = value;
      listeners.forEach((fn) => fn());
    },
    subscribe(fn) {
      listeners.add(fn);
      return () => { listeners.delete(fn); };
    },
    getSnapshot: () => current,
  };
}

export const AssistantSlotContext = createContext<AssistantSlot | null>(null);

const NOOP_SUB = () => () => {};
const NULL_SNAP = () => null;

export function useAssistantSlotValue<T>(): T | null {
  const slot = useContext(AssistantSlotContext);
  return useSyncExternalStore(
    slot ? slot.subscribe : NOOP_SUB,
    slot ? slot.getSnapshot : NULL_SNAP,
    NULL_SNAP,
  ) as T | null;
}

"use client";

import { createContext, useContext, useSyncExternalStore } from "react";

import type { AssistantState } from "./AssistantProvider";

export interface AssistantSlot {
  publish: (value: AssistantState | null) => void;
  subscribe: (fn: () => void) => () => void;
  getSnapshot: () => AssistantState | null;
}

export function createAssistantSlot(): AssistantSlot {
  let current: AssistantState | null = null;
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

export function useAssistantSlotValue(): AssistantState | null {
  const slot = useContext(AssistantSlotContext);
  return useSyncExternalStore(
    slot ? slot.subscribe : NOOP_SUB,
    slot ? slot.getSnapshot : NULL_SNAP,
    NULL_SNAP,
  );
}

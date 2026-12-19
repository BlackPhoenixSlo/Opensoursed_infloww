"use client";

import { eventBus } from "@/lib/events";
import { registerIdentityReset } from "@/lib/identityReset";

import {
  INITIAL_PROGRESS, massQueueProgressReducer, queueFrameAction, queueSeedAction,
  type Action, type QueueProgress,
} from "./massQueueProgress";

let state: QueueProgress = INITIAL_PROGRESS;
const listeners = new Set<() => void>();
let offs: (() => void)[] | null = null;
let expireTimer: ReturnType<typeof setInterval> | null = null;

function notify(): void {
  listeners.forEach((fn) => fn());
}

function syncExpiry(): void {
  if (state.queues.size > 0 && expireTimer === null) {
    expireTimer = setInterval(() => dispatchMassQueue({ type: "expired", at: Date.now() }), 60_000);
  } else if (state.queues.size === 0 && expireTimer !== null) {
    clearInterval(expireTimer);
    expireTimer = null;
  }
}

export function dispatchMassQueue(action: Action): void {
  const next = massQueueProgressReducer(state, action);
  if (next === state) return;
  state = next;
  syncExpiry();
  notify();
}

export function ensureMassQueueListening(): void {
  if (offs !== null) return;
  const onFrame = (kind: "chat_queue_update" | "chat_queue_finish") => eventBus.on(kind, (env) => {
    const action = queueFrameAction(env, kind, null, Date.now());
    if (action) dispatchMassQueue(action);
  });
  offs = [
    onFrame("chat_queue_update"),
    onFrame("chat_queue_finish"),
    eventBus.on("mass_queue_seed", (env) => {
      const action = queueSeedAction(env, null, Date.now());
      if (action) dispatchMassQueue(action);
    }),
    eventBus.on("resync", (env) => dispatchMassQueue({
      type: "cleared",
      accounts: Array.isArray(env.accounts) ? env.accounts.map(String) : null,
    })),
  ];
}

export function subscribeMassQueue(fn: () => void): () => void {
  ensureMassQueueListening();
  listeners.add(fn);
  return () => { listeners.delete(fn); };
}

export function getMassQueueSnapshot(): QueueProgress {
  return state;
}

export function resetMassQueueStore(): void {
  if (expireTimer !== null) {
    clearInterval(expireTimer);
    expireTimer = null;
  }
  if (state === INITIAL_PROGRESS) return;
  state = INITIAL_PROGRESS;
  notify();
}

export function resetMassQueueStoreForTest(): void {
  offs?.forEach((off) => off());
  offs = null;
  resetMassQueueStore();
}

registerIdentityReset(resetMassQueueStore);

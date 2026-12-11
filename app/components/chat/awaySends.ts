import { useSyncExternalStore } from "react";

import type { FanId } from "@/lib/fanId";
import { registerIdentityReset } from "@/lib/identityReset";

export interface AwaySend {
  id: number;
  accountId: string | null;
  fanId: FanId;
  fanName: string | null;
  phase: "translating" | "failed";
  why?: string;
}

export interface AwaySendsState { sends: AwaySend[]; nextId: number }

export const NO_AWAY_SENDS: AwaySendsState = { sends: [], nextId: 1 };

export type AwaySendsAction =
  | { type: "started"; send: Omit<AwaySend, "id" | "phase" | "why"> }
  | { type: "failed"; id: number; why: string }
  | { type: "ended"; id: number }
  | { type: "cleared" };

export function isAwaySendHere(s: AwaySend, accountId: string | null, fanId: FanId): boolean {
  return s.accountId === accountId && s.fanId === fanId;
}

export function awaySendsReducer(s: AwaySendsState, a: AwaySendsAction): AwaySendsState {
  switch (a.type) {
    case "started": {
      const { accountId, fanId } = a.send;
      const send: AwaySend = { ...a.send, id: s.nextId, phase: "translating" };
      return { sends: [...s.sends.filter((o) => !isAwaySendHere(o, accountId, fanId)), send], nextId: s.nextId + 1 };
    }
    case "failed":
      return s.sends.some((o) => o.id === a.id && o.phase === "translating")
        ? { ...s, sends: s.sends.map((o) => (o.id === a.id ? { ...o, phase: "failed", why: a.why } : o)) }
        : s;
    case "ended":
      return s.sends.some((o) => o.id === a.id) ? { ...s, sends: s.sends.filter((o) => o.id !== a.id) } : s;
    case "cleared":
      return s.sends.length ? { ...s, sends: [] } : s;
  }
}

let state: AwaySendsState = NO_AWAY_SENDS;
const listeners = new Set<() => void>();

export function dispatchAwaySends(a: AwaySendsAction): AwaySendsState {
  const next = awaySendsReducer(state, a);
  if (next !== state) {
    state = next;
    listeners.forEach((l) => l());
  }
  return state;
}

export function startAwaySend(send: Omit<AwaySend, "id" | "phase" | "why">): number {
  return dispatchAwaySends({ type: "started", send }).nextId - 1;
}

export function clearAwaySends(): void {
  dispatchAwaySends({ type: "cleared" });
}
registerIdentityReset(clearAwaySends);

const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => { listeners.delete(l); };
};

export function useAwaySends(): AwaySendsState {
  return useSyncExternalStore(subscribe, () => state, () => NO_AWAY_SENDS);
}

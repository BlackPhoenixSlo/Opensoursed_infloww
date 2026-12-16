import type { MassQueueSending } from "@/hooks/massQueueProgress";

export const HIDE_AFTER_MS = 10_000;

export interface UnsendState {
  asking: number | null;
  pending: ReadonlySet<number>;
  errors: ReadonlyMap<number, string>;
  released: ReadonlyMap<number, number>;
}

export type UnsendAction =
  | { type: "asked"; queueId: number }
  | { type: "declined"; queueId: number; at: number }
  | { type: "started"; queueId: number }
  | { type: "failed"; queueId: number; message: string; at: number }
  | { type: "succeeded"; queueId: number };

export const INITIAL_UNSEND: UnsendState = { asking: null, pending: new Set(), errors: new Map(), released: new Map() };

const setWithout = (s: ReadonlySet<number>, id: number) => new Set([...s].filter((x) => x !== id));
const mapWithout = <V>(m: ReadonlyMap<number, V>, id: number) => new Map([...m].filter(([k]) => k !== id));

export const held = (s: UnsendState, queueId: number): boolean => s.asking === queueId || s.pending.has(queueId);
export const canAsk = (s: UnsendState, queueId: number): boolean => s.asking === null && !s.pending.has(queueId);

export function unsendReducer(s: UnsendState, a: UnsendAction): UnsendState {
  switch (a.type) {
    case "asked":
      return canAsk(s, a.queueId) ? { ...s, asking: a.queueId, errors: mapWithout(s.errors, a.queueId) } : s;
    case "declined":
      return s.asking === a.queueId ? { ...s, asking: null, released: new Map(s.released).set(a.queueId, a.at) } : s;
    case "started":
      return {
        ...s,
        asking: s.asking === a.queueId ? null : s.asking,
        pending: new Set(s.pending).add(a.queueId),
        errors: mapWithout(s.errors, a.queueId),
      };
    case "failed":
      return {
        ...s,
        pending: setWithout(s.pending, a.queueId),
        errors: new Map(s.errors).set(a.queueId, a.message),
        released: new Map(s.released).set(a.queueId, a.at),
      };
    case "succeeded":
      return {
        ...s,
        pending: setWithout(s.pending, a.queueId),
        errors: mapWithout(s.errors, a.queueId),
        released: mapWithout(s.released, a.queueId),
      };
  }
}

export function dismissals(
  sending: readonly MassQueueSending[], s: UnsendState, now: number,
): { queueId: number; inMs: number }[] {
  return sending
    .filter((q) => q.done && !held(s, q.queueId))
    .map(({ queueId, doneAt }) => {
      const from = Math.max(doneAt ?? now, s.released.get(queueId) ?? -Infinity);
      return { queueId, inMs: Math.max(0, from + HIDE_AFTER_MS - now) };
    });
}

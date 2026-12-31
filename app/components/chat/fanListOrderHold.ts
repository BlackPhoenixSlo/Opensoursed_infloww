export const ORDER_HOLD_IDLE_MS = 500;

export interface OrderHoldState<T> {
  view: string;
  moving: boolean;
  pressing: boolean;
  held: readonly T[] | null;
}

export type OrderHoldAction<T> =
  | { type: "move"; rows: readonly T[] }
  | { type: "idle" }
  | { type: "leave" }
  | { type: "pressStart"; rows: readonly T[] }
  | { type: "pressEnd" }
  | { type: "adoptTail"; tail: readonly T[] }
  | { type: "resetFor"; view: string };

export function orderHoldView(v: {
  pagingView: string; sortMode: string; aiReplies: boolean; hidden: boolean; inboxPickKey: string;
}): string {
  return JSON.stringify([v.pagingView, v.sortMode, v.aiReplies, v.hidden, v.inboxPickKey]);
}

export function initialOrderHold<T>(view: string): OrderHoldState<T> {
  return { view, moving: false, pressing: false, held: null };
}

export function orderHoldReducer<T>(state: OrderHoldState<T>, action: OrderHoldAction<T>): OrderHoldState<T> {
  switch (action.type) {
    case "resetFor":
      return action.view === state.view ? state : initialOrderHold<T>(action.view);
    case "move":
      if (state.moving) return state;
      if (state.held !== null) return { ...state, moving: true };
      return action.rows.length === 0 ? state : { ...state, moving: true, held: action.rows };
    case "idle":
    case "leave":
      if (!state.moving) return state;
      return state.pressing ? { ...state, moving: false } : { ...state, moving: false, held: null };
    case "pressStart":
      if (state.pressing) return state;
      if (state.held !== null) return { ...state, pressing: true };
      return action.rows.length === 0 ? state : { ...state, pressing: true, held: action.rows };
    case "pressEnd":
      if (!state.pressing) return state;
      return state.moving ? { ...state, pressing: false } : { ...state, pressing: false, held: null };
    case "adoptTail":
      if (state.held === null || action.tail.length === 0) return state;
      return { ...state, held: [...state.held, ...action.tail] };
  }
}

const EMPTY: readonly never[] = [];

export interface AppliedHeldOrder<T> {
  rows: readonly T[];
  tail: readonly T[];
}

export function applyHeldOrder<T>(
  live: readonly T[],
  held: readonly T[] | null,
  keyOf: (row: T) => string,
): AppliedHeldOrder<T> {
  if (held === null) return { rows: live, tail: EMPTY };
  const heldKeys = new Set<string>();
  for (const r of held) heldKeys.add(keyOf(r));
  const liveByKey = new Map<string, T>();
  let lastHeldIdx = -1;
  for (let i = 0; i < live.length; i++) {
    const r = live[i];
    const k = keyOf(r);
    if (!liveByKey.has(k)) liveByKey.set(k, r);
    if (heldKeys.has(k)) lastHeldIdx = i;
  }
  const rows: T[] = [];
  for (const r of held) rows.push(liveByKey.get(keyOf(r)) ?? r);
  if (lastHeldIdx < 0 || lastHeldIdx + 1 >= live.length) {
    if (rows.length === live.length && rows.every((r, i) => r === live[i])) {
      return { rows: live, tail: EMPTY };
    }
    return { rows, tail: EMPTY };
  }
  const seenTail = new Set<string>();
  const tail: T[] = [];
  for (let i = lastHeldIdx + 1; i < live.length; i++) {
    const r = live[i];
    const k = keyOf(r);
    if (seenTail.has(k)) continue;
    seenTail.add(k);
    tail.push(r);
    rows.push(r);
  }
  return { rows, tail };
}

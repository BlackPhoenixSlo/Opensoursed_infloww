import type { OFMessage } from "@/lib/relay";

export const THREAD_WINDOW = 12;
export const THREAD_WINDOW_STEP = 24;
export const THREAD_ROWS_KEEP = THREAD_WINDOW + THREAD_WINDOW_STEP;
export const THREAD_ROWS_MAX = THREAD_ROWS_KEEP + THREAD_WINDOW_STEP;

// Id of the oldest rendered row. undefined = not decided yet (thread still short and loading), null = render every row.
// Anchored by id, not count, so appended rows join the window instead of pushing its top row out under the reader.
export type WindowAnchor = string | null | undefined;

export function windowStart(messages: readonly OFMessage[], anchor: WindowAnchor): number {
  if (anchor === undefined) return Math.max(0, messages.length - THREAD_WINDOW);
  if (anchor === null) return 0;
  const i = messages.findIndex((m) => String(m.id) === anchor);
  return i < 0 ? 0 : i;
}

function anchorAt(messages: readonly OFMessage[], i: number): string | null {
  return i <= 0 ? null : String(messages[i].id);
}

export function settleAnchor(messages: readonly OFMessage[], anchor: WindowAnchor, headSettled: boolean): WindowAnchor {
  if (anchor !== undefined) return anchor;
  if (messages.length > THREAD_WINDOW) return anchorAt(messages, messages.length - THREAD_WINDOW);
  return headSettled && messages.length > 0 ? null : undefined;
}

export function grownAnchor(messages: readonly OFMessage[], anchor: WindowAnchor): string | null {
  return anchorAt(messages, windowStart(messages, anchor) - THREAD_WINDOW_STEP);
}

export function includeAnchor(
  messages: readonly OFMessage[], anchor: WindowAnchor, id: string | number | null | undefined,
): WindowAnchor {
  if (id == null) return anchor;
  const i = messages.findIndex((m) => String(m.id) === String(id));
  if (i < 0 || i >= windowStart(messages, anchor)) return anchor;
  return anchorAt(messages, i - 2);
}

export type ThreadWindow = { anchor: WindowAnchor; at: number; jump: { id: string } | null };
export const THREAD_WINDOW_INIT: ThreadWindow = { anchor: undefined, at: -1, jump: null };

export type ThreadWindowAction =
  | { type: "settle"; messages: readonly OFMessage[]; headSettled: boolean; highlightId?: string | number | null }
  | { type: "grow"; messages: readonly OFMessage[] }
  | { type: "shrink"; messages: readonly OFMessage[] }
  | { type: "jump"; id: string }
  | { type: "landed" };

function liveAnchor(messages: readonly OFMessage[], { anchor, at }: ThreadWindow): WindowAnchor {
  if (typeof anchor !== "string" || messages.some((m) => String(m.id) === anchor)) return anchor;
  const i = Math.min(at, messages.length - 1);
  return i < 0 ? undefined : anchorAt(messages, i);
}

function place(state: ThreadWindow, messages: readonly OFMessage[], anchor: WindowAnchor): ThreadWindow {
  const at = typeof anchor === "string" ? messages.findIndex((m) => String(m.id) === anchor) : -1;
  return anchor === state.anchor && at === state.at ? state : { ...state, anchor, at };
}

export function threadWindowReducer(state: ThreadWindow, action: ThreadWindowAction): ThreadWindow {
  switch (action.type) {
    case "settle": {
      const m = action.messages;
      let a = settleAnchor(m, liveAnchor(m, state), action.headSettled);
      a = includeAnchor(m, a, action.highlightId);
      a = includeAnchor(m, a, state.jump?.id);
      return place(state, m, a);
    }
    case "grow":
      return place(state, action.messages, grownAnchor(action.messages, liveAnchor(action.messages, state)));
    case "shrink": {
      const m = action.messages;
      if (state.jump || m.length - windowStart(m, state.anchor) <= THREAD_ROWS_MAX) return state;
      return place(state, m, anchorAt(m, m.length - THREAD_ROWS_KEEP));
    }
    case "jump":
      return { ...state, jump: { id: action.id } };
    case "landed":
      return state.jump ? { ...state, jump: null } : state;
  }
}

import type { OFMessage } from "@/lib/relay";

export const THREAD_WINDOW = 12;
export const THREAD_WINDOW_STEP = 24;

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

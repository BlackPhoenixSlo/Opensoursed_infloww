import { createStoredValue } from "@/lib/storageSync";

import type { ActiveChip } from "./FanListFilters";
import type { FanListChipSet } from "./fanListChipSet";

export const CHIP_LABELS = {
  "owe-reply": "Owe reply",
  priority: "Priority",
  unread: "Unread",
  who_tipped: "With Tips",
  pinned: "Pinned",
  unread_tips: "Unread with tips",
  ai: "AI replies",
} as const;

export type BuiltinChipId = keyof typeof CHIP_LABELS;
export type ChipId = BuiltinChipId | `list:${string}`;
export type ChipPrefs = { order: readonly string[]; hidden: readonly string[] };

export const listChipId = (id: string | number): ChipId => `list:${id}`;
export const isBuiltinChip = (id: string): id is BuiltinChipId => Object.hasOwn(CHIP_LABELS, id);
export const activeChipId = (chip: ActiveChip): string => (chip.kind === "folder" ? listChipId(chip.listId) : chip.key);

export function defaultChipIds(chips: FanListChipSet, listIds: readonly (string | number)[], ai: boolean): ChipId[] {
  return [
    "owe-reply",
    ...(chips.priority ? ["priority" as const] : []),
    "unread",
    ...(chips.who_tipped ? ["who_tipped" as const] : []),
    ...(chips.pinned ? ["pinned" as const] : []),
    ...(chips.unread_tips ? ["unread_tips" as const] : []),
    ...listIds.map(listChipId),
    ...(ai ? ["ai" as const] : []),
  ];
}

export function arrangeChips<T extends string>(ids: readonly T[], order: readonly string[]): T[] {
  const out = order.filter((id): id is T => (ids as readonly string[]).includes(id));
  ids.forEach((id, i) => {
    if (!out.includes(id)) out.splice(i === 0 ? 0 : out.indexOf(ids[i - 1]) + 1, 0, id);
  });
  return out;
}

export function moveChip<T>(ids: readonly T[], from: number, to: number): T[] {
  const next = ids.slice();
  const [picked] = next.splice(from, 1);
  next.splice(to, 0, picked);
  return next;
}

export function withOrder(prefs: ChipPrefs, shown: readonly string[]): ChipPrefs {
  const queue = shown.slice();
  const base = [...prefs.order, ...shown.filter((id) => !prefs.order.includes(id))];
  return { ...prefs, order: base.map((id) => (shown.includes(id) ? queue.shift()! : id)) };
}

export function withHidden(prefs: ChipPrefs, id: string, hidden: boolean): ChipPrefs {
  const rest = prefs.hidden.filter((h) => h !== id);
  return { ...prefs, hidden: hidden ? [...rest, id] : rest };
}

const EMPTY: ChipPrefs = { order: [], hidden: [] };
const strings = (v: unknown): string[] =>
  Array.isArray(v) ? [...new Set(v.filter((x): x is string => typeof x === "string"))] : [];

export function decodeChipPrefs(raw: string | null): ChipPrefs {
  if (!raw) return EMPTY;
  try {
    const v = JSON.parse(raw) as Partial<ChipPrefs> | null;
    return { order: strings(v?.order), hidden: strings(v?.hidden).filter((id) => id !== "all") };
  } catch {
    return EMPTY;
  }
}

export const { use: useChipPrefs } = createStoredValue<ChipPrefs>(
  "chatterly:fan-list-chips", "chatterly-fan-list-chips-change", EMPTY, decodeChipPrefs, (v) => JSON.stringify(v),
);

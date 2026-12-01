import {
  ALL, NO_STEP, sequenceSteps, sidebarItems, UNCATEGORIZED, type EntryKind, type SeqSort, type SidebarItem,
} from "@/components/growth/scriptsPageState";
import type { ScriptSourceSlot } from "@/lib/chatSlots";
import type { SavedReply, SavedReplySequenceMeta } from "@/lib/relay";
import type { PickedTemplate } from "./TemplatePicker";

export type PopoverTab = EntryKind;
export type SlashTab = "all" | "script" | "sequence";

export interface PopoverState {
  tab: PopoverTab;
  sel: { tag: string; sequence: string | null };
  q: string;
  expanded: boolean;
  slashTab: SlashTab;
}

export const INITIAL: PopoverState = {
  tab: "tag", sel: { tag: ALL, sequence: null }, q: "", expanded: true, slashTab: "script",
};

export type Action =
  | { type: "open"; runningSequence: string | null }
  | { type: "tab"; tab: PopoverTab }
  | { type: "select"; kind: PopoverTab; id: string }
  | { type: "q"; q: string }
  | { type: "expanded" }
  | { type: "slashTab"; tab: SlashTab }
  | { type: "close" };

export function scriptsPopoverReducer(s: PopoverState, a: Action): PopoverState {
  switch (a.type) {
    case "open":
      return a.runningSequence ? { ...s, tab: "sequence", sel: { ...s.sel, sequence: a.runningSequence } } : s;
    case "tab":
      return { ...s, tab: a.tab };
    case "select":
      return { ...s, sel: { ...s.sel, [a.kind]: a.id } };
    case "q":
      return { ...s, q: a.q };
    case "expanded":
      return { ...s, expanded: !s.expanded };
    case "slashTab":
      return { ...s, slashTab: a.tab };
    case "close":
      return s.q === "" && s.slashTab === "script" ? s : { ...s, q: "", slashTab: "script" };
  }
}

export interface PopoverItem {
  pick: PickedTemplate;
  reply: SavedReply | null;
}

export const POPOVER_SORT: Record<EntryKind, SeqSort> = {
  tag: { by: "name", order: "asc" },
  sequence: { by: "custom", order: "asc" },
};

export type PopoverEntries = Record<EntryKind, SidebarItem[]>;

export function popoverEntries(
  items: readonly PopoverItem[], metas: ReadonlyMap<string, SavedReplySequenceMeta>,
): PopoverEntries {
  return sidebarItems(items.flatMap((i) => (i.reply ? [i.reply] : [])), [], metas, POPOVER_SORT);
}

const needleOf = (q: string) => q.trim().toLowerCase();

const haystacks = new WeakMap<PickedTemplate, string>();
function haystackOf(t: PickedTemplate): string {
  let h = haystacks.get(t);
  if (h === undefined) {
    h = [t.title, t.text, t.scriptId].map((v) => (v ?? "").toLowerCase()).join("\n");
    haystacks.set(t, h);
  }
  return h;
}

export function filterByQuery<T extends PopoverItem>(items: readonly T[], q: string): readonly T[] {
  const needle = needleOf(q);
  return needle ? items.filter((i) => haystackOf(i.pick).includes(needle)) : items;
}

export function sourceVisible(
  items: readonly PopoverItem[],
  q: string,
  pinned: string | null,
  source: Pick<ScriptSourceSlot, "owns" | "searchPrefix"> | null,
): readonly PopoverItem[] {
  if (!source || needleOf(q).startsWith(source.searchPrefix)) return items;
  return items.filter((i) => !source.owns(i.pick.scriptId) || i.pick.scriptId === pinned);
}

export function runningSequence(
  items: readonly PopoverItem[], pinned: string | null, active: string | null,
): string | null {
  return [pinned, active].find((id) => id && items.some((i) => i.pick.scriptId === id)) ?? null;
}

export function paneEntry(
  items: readonly PopoverItem[], sequences: readonly string[], s: PopoverState,
): string | null {
  if (s.tab === "sequence") {
    const id = s.sel.sequence;
    return id != null && sequences.includes(id) ? id : sequences[0] ?? null;
  }
  const tag = s.sel.tag;
  return tag === ALL || tag === UNCATEGORIZED || items.some((i) => i.reply?.tags?.includes(tag)) ? tag : ALL;
}

export interface PaneRow extends PopoverItem {
  label?: string;
  sequence: string | null;
}

const padStep = (label: string) => {
  if (label === NO_STEP) return label;
  const [step, option] = label.split(".");
  return option ? `${step.padStart(2, "0")}.${option}` : step.padStart(2, "0");
};

export function cardName(t: PickedTemplate): string {
  const lead = t.text.trim().split("\n")[0].trim();
  return t.title?.trim() || (lead.length > 80 ? `${lead.slice(0, 79)}…` : lead);
}

function bySequence(items: readonly PopoverItem[]): Map<string, PopoverItem[]> {
  const groups = new Map<string, PopoverItem[]>();
  for (const i of items) {
    const id = i.pick.scriptId;
    if (!i.reply || !id) continue;
    const group = groups.get(id);
    if (group) group.push(i);
    else groups.set(id, [i]);
  }
  return groups;
}

function stepRows(group: readonly PopoverItem[], sequence: string | null): PaneRow[] {
  const byReply = new Map(group.flatMap((i) => (i.reply ? [[i.reply, i] as const] : [])));
  return sequenceSteps([...byReply.keys()]).map(({ r, label }) => ({ ...byReply.get(r)!, label: padStep(label), sequence }));
}

export function paneRows(items: readonly PopoverItem[], entry: string | null, s: PopoverState): readonly PaneRow[] {
  if (s.tab === "sequence") {
    return entry == null ? [] : filterByQuery(stepRows(items.filter((i) => i.pick.scriptId === entry), null), s.q);
  }
  const rows = entry === ALL ? items
    : entry === UNCATEGORIZED ? items.filter((i) => i.reply && !(i.reply.tags ?? []).length)
      : items.filter((i) => i.reply?.tags?.includes(entry!));
  return filterByQuery(rows, s.q).map((i) => ({ ...i, sequence: null }));
}

export function slashRows(
  items: readonly PopoverItem[], sequences: readonly string[], q: string, tab: SlashTab,
): readonly PaneRow[] {
  const scripts = tab === "sequence" ? [] : filterByQuery(items, q);
  const needle = needleOf(q);
  const groups = tab === "script" ? null : bySequence(items);
  const runs = groups
    ? sequences.filter((name) => name.toLowerCase().includes(needle)).flatMap((name) => stepRows(groups.get(name) ?? [], name))
    : [];
  return [
    ...scripts.filter((i) => i.pick.isWelcome),
    ...scripts.filter((i) => !i.pick.isWelcome),
  ].map((i): PaneRow => ({ ...i, sequence: null })).concat(runs);
}

export interface PaneView {
  entries: PopoverEntries;
  entry: string | null;
  rows: readonly PaneRow[];
}

export function paneView(
  pool: readonly PopoverItem[], metas: ReadonlyMap<string, SavedReplySequenceMeta>, s: PopoverState, slash: string | null = null,
): PaneView {
  const entries = popoverEntries(pool, metas);
  const sequences = entries.sequence.map((e) => e.id);
  const entry = paneEntry(pool, sequences, s);
  return { entries, entry, rows: slash === null ? paneRows(pool, entry, s) : slashRows(pool, sequences, slash, s.slashTab) };
}

export function slashSheet(composerTop: number, view: { top: number; height: number }): { top: number; maxHeight: number } {
  const bottom = view.top + view.height;
  const edge = Math.min(Math.max(composerTop, view.top), bottom);
  return edge > view.top
    ? { top: edge, maxHeight: Math.min(view.height * 0.8, edge - view.top) }
    : { top: bottom, maxHeight: view.height * 0.8 };
}

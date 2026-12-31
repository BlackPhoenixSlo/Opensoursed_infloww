import {
  ALL, sidebarItems, UNCATEGORIZED, type EntryKind, type SeqSort, type SidebarItem,
} from "@/components/growth/scriptsPageState";
import { NO_STEP, sequenceSteps } from "@/lib/sequenceSteps";
import type { ScriptSourceSlot } from "@/lib/chatSlots";
import { filterByQuery as filterBy, lowerFieldsCache, needleOf, rankByQuery as rankBy, scriptName } from "@/lib/scriptSearch";
import { priceText } from "@/lib/platformCurrency";
import type { AccountPlatform } from "@/lib/platformTable";
import { fmtAgo, fmtDateTime } from "@/lib/format";
import type { FanVaultEntry } from "@/hooks/useFanVaultHistory";
import type { FanSentScript, SavedReply, SavedReplySequenceMeta, VaultMedia } from "@/lib/relay";
import type { PickedTemplate } from "./TemplatePicker";

export type PopoverTab = EntryKind;
export type SlashTab = "all" | "script" | "sequence";

export interface PopoverState {
  surface: "closed" | "pill" | "manage";
  autoLand: "any" | "cursor" | "done";
  tab: PopoverTab;
  sel: { tag: string; sequence: string | null };
  q: string;
  expanded: boolean;
  slashTab: SlashTab;
}

export const INITIAL: PopoverState = {
  surface: "closed", autoLand: "done", tab: "tag", sel: { tag: ALL, sequence: null }, q: "", expanded: true, slashTab: "all",
};

export type Action =
  | { type: "open"; runningSequence: string | null; fromHistory?: boolean }
  | { type: "running"; name: string | null; fromHistory?: boolean }
  | { type: "manage" }
  | { type: "slash"; active: boolean }
  | { type: "tab"; tab: PopoverTab }
  | { type: "select"; kind: PopoverTab; id: string }
  | { type: "q"; q: string }
  | { type: "expanded" }
  | { type: "slashTab"; tab: SlashTab }
  | { type: "close" };

export function sequencesOnly(s: PopoverState, on: boolean): PopoverState {
  return on && s.tab === "tag" ? { ...s, tab: "sequence" } : s;
}

export function scriptsPopoverReducer(s: PopoverState, a: Action): PopoverState {
  switch (a.type) {
    case "open":
      return {
        ...s, surface: "pill", autoLand: a.fromHistory ? "cursor" : a.runningSequence ? "done" : "any",
        ...(a.runningSequence && { tab: "sequence", sel: { ...s.sel, sequence: a.runningSequence } }),
      };
    case "running":
      return s.surface === "pill" && a.name && (s.autoLand === "any" || (s.autoLand === "cursor" && !a.fromHistory))
        ? { ...s, autoLand: a.fromHistory ? "cursor" : "done", tab: "sequence", sel: { ...s.sel, sequence: a.name } }
        : s;
    case "manage":
      return { ...s, surface: "manage", autoLand: "done", q: "", slashTab: INITIAL.slashTab };
    case "slash":
      if (a.active) return s.surface === "pill" ? scriptsPopoverReducer(s, { type: "close" }) : s;
      return s.slashTab === INITIAL.slashTab ? s : { ...s, slashTab: INITIAL.slashTab };
    case "tab":
      return { ...s, tab: a.tab, autoLand: "done" };
    case "select":
      return { ...s, autoLand: "done", sel: { ...s.sel, [a.kind]: a.id } };
    case "q":
      return { ...s, q: a.q, autoLand: "done" };
    case "expanded":
      return { ...s, expanded: !s.expanded };
    case "slashTab":
      return { ...s, slashTab: a.tab };
    case "close": {
      const reset = { ...INITIAL, expanded: s.expanded };
      return (Object.keys(reset) as (keyof PopoverState)[]).every((key) => s[key] === reset[key]) ? s : reset;
    }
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

const pickNames = lowerFieldsCache<PickedTemplate>((t) => [cardName(t), t.scriptId]);
const pickText = lowerFieldsCache<PickedTemplate>((t) => [t.text]);
const fieldsOf = (i: PopoverItem) => ({ names: pickNames(i.pick), rest: pickText(i.pick) });

function filterByQuery<T extends PopoverItem>(items: readonly T[], q: string): readonly T[] {
  return filterBy(items, q, fieldsOf, true);
}

export function rankByQuery<T extends PopoverItem>(items: readonly T[], q: string): readonly T[] {
  return rankBy(items, q, fieldsOf, true);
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
  items: readonly PopoverItem[], pinned: string | null, active: string | null, lastSent: string | null = null,
): { name: string | null; fromHistory?: boolean } {
  const has = (id: string | null): id is string => !!id && items.some((i) => i.pick.scriptId === id);
  const cursor = [pinned, active].find(has);
  if (cursor) return { name: cursor };
  return has(lastSent) ? { name: lastSent, fromHistory: true } : { name: null };
}

export interface FanSentView {
  byId: ReadonlyMap<number, FanSentScript>;
  sequences: ReadonlySet<string>;
  boughtMedia: ReadonlySet<string>;
}

export const NO_FAN_SENT: FanSentView = { byId: new Map(), sequences: new Set(), boughtMedia: new Set() };

export function fanSentView(
  rows: readonly FanSentScript[] | undefined, byMedia?: Record<string, FanVaultEntry>,
): FanSentView {
  const boughtMedia = new Set(Object.keys(byMedia ?? {}).filter((id) => byMedia![id].was_purchased));
  if (!rows?.length) return boughtMedia.size ? { ...NO_FAN_SENT, boughtMedia } : NO_FAN_SENT;
  const seqs = rows.flatMap((r) => (r.script_id ? [r.script_id] : []));
  return { byId: new Map(rows.map((r) => [r.id, r])), sequences: new Set(seqs), boughtMedia };
}

export interface SentBadge {
  text: string;
  tone: "ok" | "dim";
  title: string;
}

export function sentBadge(row: FanSentScript, now: number, platform: AccountPlatform): SentBadge {
  const times = row.sends === 1 ? "once" : `${row.sends} times`;
  const title = `Sent to this fan ${times}, last ${fmtDateTime(row.last_sent_at)}`;
  const age = fmtAgo(row.last_sent_at, Math.max(now, Date.parse(row.last_sent_at)));
  return row.bought
    ? { text: `Bought ${priceText(platform, row.bought_cents ?? row.price_cents, row)}`, tone: "ok", title }
    : { text: `Sent ${age ?? "at an unknown time"}`, tone: "dim", title };
}

export function markSentSequences(entries: PopoverEntries, sent: ReadonlySet<string>): PopoverEntries {
  if (sent.size === 0) return entries;
  return { ...entries, sequence: entries.sequence.map((e) => (sent.has(e.id) ? { ...e, name: `✓ ${e.name}` } : e)) };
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
  return scriptName(t.title, t.text);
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
  return rankByQuery(rows, s.q).map((i) => ({ ...i, sequence: null }));
}

type SlashHit = { seq: string } | { item: PopoverItem };
const hitFields = (h: SlashHit) => ("seq" in h ? { names: [needleOf(h.seq)] } : fieldsOf(h.item));

export function slashRows(
  items: readonly PopoverItem[], sequences: readonly string[], q: string, tab: SlashTab,
): readonly PaneRow[] {
  const hits = rankBy<SlashHit>([
    ...(tab === "script" ? [] : sequences.map((seq) => ({ seq }))),
    ...(tab === "sequence" ? [] : items.map((item) => ({ item }))),
  ], q, hitFields, true);
  const runs = hits.flatMap((h) => ("seq" in h ? [h.seq] : []));
  const inRun = new Set(runs);
  const scripts = hits.flatMap((h) => ("item" in h && !inRun.has(h.item.pick.scriptId ?? "") ? [h.item] : []));
  const groups = bySequence(items);
  return [
    ...runs.flatMap((name) => stepRows(groups.get(name) ?? [], name)),
    ...[...scripts.filter((i) => i.pick.isWelcome), ...scripts.filter((i) => !i.pick.isWelcome)]
      .map((i): PaneRow => ({ ...i, sequence: null })),
  ];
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

export const OVERLAY_Z = { panel: "z-[100]", preview: "z-[110]", lightbox: "z-[120]" } as const;

export type AnchorBox = Pick<DOMRect, "top" | "left" | "right" | "bottom">;

export type PreviewCoords = { top: number; left: number; width: number };

const PREVIEW_MIN_WIDTH = 320;

export function clampPreviewCoords(
  anchor: AnchorBox,
  size: { width: number; height: number },
  viewport: { width: number; height: number },
  gap = 8,
  pad = 8,
): PreviewCoords | null {
  const rightLeft = Math.max(pad, anchor.right + gap);
  const rightRoom = viewport.width - pad - rightLeft;
  const leftRight = Math.min(viewport.width - pad, anchor.left - gap);
  const leftRoom = leftRight - pad;
  let left: number;
  let width: number;
  if (size.width <= rightRoom) {
    left = rightLeft;
    width = size.width;
  } else if (size.width <= leftRoom) {
    left = leftRight - size.width;
    width = size.width;
  } else {
    const room = Math.max(rightRoom, leftRoom);
    if (room < PREVIEW_MIN_WIDTH) return null;
    width = room;
    left = rightRoom >= leftRoom ? rightLeft : leftRight - width;
  }
  const h = Math.min(size.height, Math.max(0, viewport.height - pad * 2));
  const top = Math.max(pad, Math.min(anchor.top, viewport.height - h - pad));
  return { top, left, width };
}

export interface HoverPreview {
  row: PaneRow;
  anchor: AnchorBox;
}

export interface LightboxState {
  media: readonly VaultMedia[];
  index: number;
}

export interface OverlayState {
  hover: HoverPreview | null;
  lightbox: LightboxState | null;
}

export type OverlayAction =
  | { type: "hover"; row: PaneRow; anchor: AnchorBox }
  | { type: "hideHover" }
  | { type: "openLightbox"; media: readonly VaultMedia[]; index: number }
  | { type: "setLightboxIndex"; index: number }
  | { type: "closeLightbox" };

export const OVERLAY_INIT: OverlayState = { hover: null, lightbox: null };

export function overlayReducer(s: OverlayState, a: OverlayAction): OverlayState {
  switch (a.type) {
    case "hover":
      return s.lightbox ? s : { ...s, hover: { row: a.row, anchor: a.anchor } };
    case "hideHover":
      return s.hover ? { ...s, hover: null } : s;
    case "openLightbox":
      return { hover: null, lightbox: { media: a.media, index: a.index } };
    case "setLightboxIndex":
      return s.lightbox ? { ...s, lightbox: { ...s.lightbox, index: a.index } } : s;
    case "closeLightbox":
      return s.lightbox ? { ...s, lightbox: null } : s;
  }
}

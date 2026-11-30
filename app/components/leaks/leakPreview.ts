import { parseUtc } from "@/lib/format";
import { buildUrl } from "@/lib/relay";

import { uniqueBy } from "./leakPump";
import type { Verdict } from "./leakPerson";
import { leakKind, type LeakKind } from "./leakTable";
import { dayLabel, seenNote, type Leak, type LeakPill, type LeakPreview } from "./leakView";

export type ThumbState = "placeholder" | "blurred" | "clear";

export const PREVIEW_LABEL = "Google preview · image may be unrelated";
export const SITE_LABEL = "Leak site image · may be unrelated";
export const MIXED_LABEL = "Google previews and leak site images · may be unrelated";
export const PREVIEW_FAILED = "Preview unavailable";
export const STRIP_MAX = 24;
export const RETRY_MS = 1500;

export function createThumbQueue(max: number) {
  const pending = new Set<() => void>();
  let active = 0;

  function admit() {
    for (const start of pending) {
      if (active >= max) break;
      pending.delete(start);
      active++;
      start();
    }
  }

  return (ready: (release: () => void) => void) => {
    const start = () => ready(release);
    let released = false;
    const release = () => {
      if (released) return;
      released = true;
      if (!pending.delete(start)) active--;
      admit();
    };
    pending.add(start);
    admit();
    return release;
  };
}

export type Tile = {
  key: string;
  leakId: string;
  accountId: string;
  site: string;
  title: string;
  url: string;
  kind: LeakKind;
  pill: LeakPill;
  pillTip: string | undefined;
  seen: string;
  thumb: boolean;
  vertical: LeakPreview["vertical"] | null;
  creator?: string;
};

export const thumbState = (previewsOn: boolean, revealed: boolean): ThumbState =>
  !previewsOn ? "placeholder" : revealed ? "clear" : "blurred";

const VERTICAL: Record<Exclude<LeakPreview["vertical"], "site">, string> = { images: "Google Images", videos: "Google Videos" };

export const tileLabel = (t: Pick<Tile, "vertical">) => (t.vertical === "site" ? SITE_LABEL : PREVIEW_LABEL);

export function tilesLabel(tiles: Pick<Tile, "vertical">[]): string {
  const site = tiles.filter((t) => t.vertical === "site").length;
  return !site ? PREVIEW_LABEL : site === tiles.length ? SITE_LABEL : MIXED_LABEL;
}

export const at = (iso: string | null | undefined) => parseUtc(iso ?? undefined)?.getTime() ?? 0;

const isSite = (l: Leak) => Number(l.preview?.vertical === "site");

export const newestSeen = (a: Leak, b: Leak) =>
  isSite(a) - isSite(b) || at(b.preview?.seen_at) - at(a.preview?.seen_at) || at(b.first_seen_at) - at(a.first_seen_at);

function tile(l: Leak, accountId: string, now: Date, tz: string): Tile {
  const p = l.preview;
  const day = p && dayLabel(p.seen_at, now, tz);
  const googleVisible = !!p && p.vertical !== "site" && l.pill === "not_checked";
  return {
    key: `${accountId}:${l.leak_id}`,
    leakId: l.leak_id,
    accountId,
    site: l.leak_site,
    title: l.title || l.url,
    url: l.url,
    kind: leakKind(l),
    pill: googleVisible ? "live" : l.pill,
    pillTip: googleVisible ? "Visible on Google" : undefined,
    seen: p ? [p.vertical === "site" ? `Seen on ${l.leak_site}` : `Seen in ${VERTICAL[p.vertical]}`, day].filter(Boolean).join(" · ") : seenNote(l, now, tz),
    thumb: p != null,
    vertical: p?.vertical ?? null,
  };
}

export function previewTiles(leaks: Leak[], creatorId: string, now: Date, tz: string): Tile[] {
  const tiles = leaks.filter((l) => l.preview).sort(newestSeen).map((l) => tile(l, l.account_id ?? creatorId, now, tz));
  return uniqueBy(tiles, (t) => t.key);
}

export function roundRobin<T>(items: T[], keyOf: (item: T) => string): T[][] {
  const queues = new Map<string, T[]>();
  for (const item of items) {
    const q = queues.get(keyOf(item));
    if (q) q.push(item);
    else queues.set(keyOf(item), [item]);
  }
  const rounds: T[][] = [];
  for (let i = 0; ; i++) {
    const round = [...queues.values()].flatMap((q) => q[i] ?? []);
    if (!round.length) return rounds;
    rounds.push(round);
  }
}

export function bestFirst<T extends { key: string; pill: LeakPill }>(
  tiles: T[], of: (key: string) => Verdict,
): T[] {
  const rank = (t: T) => {
    const verdict = of(t.key);
    if (verdict === "other") return 4;
    return (t.pill === "live" ? 0 : 2) + (verdict === "person" ? 0 : 1);
  };
  return [...tiles].sort((a, b) => rank(a) - rank(b));
}

export function stripTiles(
  rows: Leak[], names: Record<string, string>, now: Date, tz: string, verdict: (key: string) => Verdict,
): Tile[] {
  const shown = rows.filter((l) => l.preview != null && l.account_id && l.account_id in names).sort(newestSeen)
    .map((l) => ({ ...tile(l, l.account_id!, now, tz), creator: names[l.account_id!] }));
  return roundRobin(bestFirst(uniqueBy(shown, (t) => t.key), verdict), (t) => t.accountId).flat();
}

export function visibleStripTiles(ordered: Tile[], of: (key: string) => Verdict, exhausted: ReadonlySet<string>): Tile[] {
  const usable = (t: Tile) => of(t.key) !== "other" && !exhausted.has(t.key);
  const first = new Map<string, Tile>();
  for (const tile of ordered) {
    const current = first.get(tile.accountId);
    if (!current || (!usable(current) && usable(tile))) first.set(tile.accountId, tile);
  }
  const primary = new Set(first.values());
  const extras = ordered.filter((t) => !primary.has(t) && usable(t));
  return roundRobin([...primary, ...extras], (t) => t.accountId).flat().slice(0, Math.max(STRIP_MAX, primary.size));
}

export function stepTile<T extends { key: string }>(tiles: T[], key: string, dir: 1 | -1): T | null {
  if (!tiles.length) return null;
  const i = tiles.findIndex((t) => t.key === key);
  return tiles[i < 0 ? 0 : (i + dir + tiles.length) % tiles.length];
}

export const thumbSrc = (t: Pick<Tile, "accountId" | "leakId">, scopeAccountId: string | null) =>
  buildUrl(`/admin/leaks/watches/${encodeURIComponent(t.accountId)}/leaks/${encodeURIComponent(t.leakId)}/thumb`
    + (scopeAccountId ? `?account_id=${encodeURIComponent(scopeAccountId)}` : ""));

export type TilePhase = "first" | "waiting" | "retry" | "failed";
export type TileState = { phase: TilePhase };
export type TileAction = { type: "error" } | { type: "retry" } | { type: "refresh" };
export const TILE_START: TileState = { phase: "first" };

export function tileReducer(state: TileState, action: TileAction): TileState {
  if (action.type === "refresh") return state.phase === "failed" ? TILE_START : state;
  if (state.phase === "failed") return state;
  if (action.type === "retry") return state.phase === "waiting" ? { phase: "retry" } : state;
  if (state.phase === "first") return { phase: "waiting" };
  return state.phase === "retry" ? { phase: "failed" } : state;
}

export type TileView =
  | { image: false; failed: boolean }
  | { image: true; blurred: boolean; pressed: boolean; label: "Reveal" | "Hide"; attempt: 0 | 1; hidden: boolean; checking: boolean };

export function tileView(
  state: TileState, thumb: boolean, revealed: boolean, verdict: Verdict,
): TileView {
  const s = thumbState(thumb, revealed);
  const failed = state.phase === "failed";
  if (s === "placeholder" || failed || verdict === "other") return { image: false, failed: s !== "placeholder" && failed };
  const clear = s === "clear";
  return { image: true, blurred: !clear, pressed: clear, label: clear ? "Hide" : "Reveal",
    attempt: state.phase === "retry" ? 1 : 0, hidden: state.phase === "waiting", checking: verdict === "unknown" };
}

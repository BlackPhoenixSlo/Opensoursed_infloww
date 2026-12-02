import { ALL, UNCATEGORIZED, type EntryKind, type SidebarItem } from "@/components/growth/scriptsPageState";
import type { SavedReply } from "@/lib/relay";

export interface ScriptStat {
  sends: number;
  paidSends: number;
  buys: number;
  revenueCents: number;
}

export type ScriptStats = ReadonlyMap<number, ScriptStat>;

export interface GroupStats {
  count: number;
  convPct: number | null;
  revenueCents: number | null;
}

export function cardStats(reply: Pick<SavedReply, "id" | "sent_count">, map?: ScriptStats): ScriptStat {
  const s = map?.get(reply.id);
  return s ?? {
    sends: reply.sent_count ?? 0,
    paidSends: 0,
    buys: 0,
    revenueCents: 0,
  };
}

export const showsSales = (s: ScriptStat): boolean => s.paidSends > 0;

interface Pool {
  count: number;
  paid: number;
  buys: number;
  cents: number;
}

const emptyPool = (): Pool => ({ count: 0, paid: 0, buys: 0, cents: 0 });

function addTo(p: Pool, s: ScriptStat | undefined): void {
  p.count += 1;
  if (!s) return;
  p.paid += s.paidSends;
  p.buys += s.buys;
  p.cents += s.revenueCents;
}

const pooled = ({ count, paid, buys, cents }: Pool): GroupStats =>
  paid > 0 ? { count, convPct: (buys / paid) * 100, revenueCents: cents } : { count, convPct: null, revenueCents: null };

export const fmtConv = (p: number | null): string => (p == null ? "—" : `${p.toFixed(2)}%`);

export function fmtRevenue(cents: number | null, { dollar }: { dollar: boolean }): string {
  if (cents == null) return "—";
  const v = (cents / 100).toFixed(2);
  return dollar ? `$${v}` : v;
}

function withStats(
  kind: EntryKind, items: readonly SidebarItem[], replies: readonly SavedReply[], map: ScriptStats | undefined,
): SidebarItem[] {
  if (!map) return [...items];
  const fixed = new Map<string, Pool>([[ALL, emptyPool()], [UNCATEGORIZED, emptyPool()]]);
  const named = new Map<string, Pool>();
  const pool = (name: string) => {
    let p = named.get(name);
    if (!p) named.set(name, (p = emptyPool()));
    return p;
  };
  for (const r of replies) {
    const s = map.get(r.id);
    if (kind === "sequence") {
      if (r.script_id) addTo(pool(r.script_id), s);
      continue;
    }
    const tags = new Set(r.tags ?? []);
    addTo(fixed.get(ALL)!, s);
    if (!tags.size) addTo(fixed.get(UNCATEGORIZED)!, s);
    for (const t of tags) addTo(pool(t), s);
  }
  return items.map((i) => ({
    ...i,
    stats: pooled((kind === "tag" ? fixed.get(i.id) : undefined) ?? named.get(i.id) ?? emptyPool()),
  }));
}

export function entriesWithStats(
  entries: Record<EntryKind, SidebarItem[]>, replies: readonly SavedReply[], map: ScriptStats | undefined,
): Record<EntryKind, SidebarItem[]> {
  return {
    tag: withStats("tag", entries.tag, replies, map),
    sequence: withStats("sequence", entries.sequence, replies, map),
  };
}

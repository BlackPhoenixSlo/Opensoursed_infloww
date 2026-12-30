import type { FanBumps } from "@/hooks/rosterBumps";
import { TAB_KEYS, type GroupCount, type InboxCount, type RosterCount, type TabCounts, type TabKey } from "@/hooks/useRosterCounts";
import type { FreshnessValues } from "@/lib/creatorFreshness";
import type { InboxModel } from "@/lib/splitInbox";

type Slot = FreshnessValues["unread_total"];

export interface InboxSource {
  slot: Slot;
  count: InboxCount | GroupCount | undefined;
  picked: boolean;
}

export function inboxPicks(models: readonly InboxModel[]): Readonly<Record<string, number>> {
  return Object.fromEntries(models.flatMap((m) => (m.pick != null && (m.groupCount ?? 0) > 1 ? [[m.accountId, m.pick]] : [])));
}

export function badgeSource(slot: Slot, count: RosterCount | undefined, pick: number | undefined): InboxSource {
  if (pick === undefined) return { slot, count, picked: false };
  return { slot: undefined, count: count?.groups?.[String(pick)], picked: true };
}

export function pendingIn(fans: FanBumps | undefined, since: number, keep: ((fanId: string) => boolean) | null): number {
  return Object.entries(fans ?? {}).filter(([fan, at]) => at > since && (keep === null || keep(fan))).length;
}

export function oweTotal(
  creators: readonly string[], picks: Readonly<Record<string, number>>,
  slotOf: (aid: string) => Slot, counts: Readonly<Record<string, RosterCount>>,
  fallback: (creators: ReadonlySet<string>) => number,
): number {
  const unknown = new Set<string>();
  let sum = 0;
  for (const aid of creators) {
    const { slot, count } = badgeSource(slotOf(aid), counts[aid], picks[aid]);
    const n = typeof slot?.amber === "number" ? slot.amber : count?.owe_reply;
    if (typeof n === "number") sum += n;
    else unknown.add(aid);
  }
  return unknown.size ? sum + fallback(unknown) : sum;
}

export interface TabTotals extends TabCounts {
  short?: readonly TabKey[];
}

export function tabTotals(
  creators: readonly string[], picks: Readonly<Record<string, number>>, counts: Readonly<Record<string, RosterCount>>,
  open: string | null, openIsWhole: boolean, openRows: (creators: ReadonlySet<string> | null) => number,
  honours: (aid: string, tab: TabKey) => boolean,
): TabTotals {
  const out: TabTotals = {};
  const short: TabKey[] = [];
  for (const tab of TAB_KEYS) {
    if (tab === open && openIsWhole) {
      out[tab] = openRows(null);
      continue;
    }
    const asked = creators.filter((aid) => honours(aid, tab));
    const known = asked.map((aid) => badgeSource(undefined, counts[aid], picks[aid]).count?.tabs?.[tab]);
    const unknown = new Set(asked.filter((_, i) => known[i] === undefined));
    if (unknown.size === asked.length && tab !== open) continue;
    out[tab] = known.reduce<number>((sum, n) => sum + (n ?? 0), 0) + (tab === open && unknown.size ? openRows(unknown) : 0);
    if (asked.some((aid) => counts[aid]?.tabs_short)) short.push(tab);
  }
  return short.length ? { ...out, short } : out;
}

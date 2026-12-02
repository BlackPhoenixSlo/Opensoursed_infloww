import type { VaultMediaStat } from "@/hooks/useVaultMediaStats";

export const STATS_SORTS = [
  { value: "sent", label: "Send count" },
  { value: "unlocks", label: "Unlock count" },
  { value: "unlock_rate", label: "Unlock rate" },
  { value: "recent", label: "Recently used" },
] as const;
export type StatsSort = (typeof STATS_SORTS)[number]["value"];

export function isStatsSort(v: unknown): v is StatsSort {
  return STATS_SORTS.some((s) => s.value === v);
}

export function sortByStats<T extends { id: number }>(
  items: T[], byMedia: Record<string, VaultMediaStat>, sort: StatsSort,
): T[] {
  const key = (st: VaultMediaStat): number[] => {
    switch (sort) {
      case "sent": return [st.sent, st.unlocks];
      case "unlocks": return [st.unlocks, st.unlock_rate ?? -1];
      case "unlock_rate": return [st.unlock_rate ?? -1, st.unlocks];
      case "recent": return [st.last_sent_at ? Date.parse(st.last_sent_at) : -1];
    }
  };
  const ranked = items.map((m, i) => ({ m, i, k: byMedia[String(m.id)] ? key(byMedia[String(m.id)]) : null }));
  ranked.sort((a, b) => {
    if (!a.k || !b.k) return a.k ? -1 : b.k ? 1 : a.i - b.i;
    for (let j = 0; j < a.k.length; j++) if (a.k[j] !== b.k[j]) return b.k[j] - a.k[j];
    return a.i - b.i;
  });
  return ranked.map((r) => r.m);
}

export function statsLabel(st: VaultMediaStat): string {
  const rate = st.unlock_rate == null ? "" : ` · ${Math.round(st.unlock_rate * 100)}%`;
  return `Sent ${st.sent} · Unlock ${st.unlocks}${rate}`;
}

// What "Hide content viewed or unlocked" removes (bought, free, or on the feed); a PPV left locked stays.
export function seenByFan(status: string | null): boolean {
  return status === "unlocked" || status === "free" || status === "on-wall";
}

export function usedOnAccount(id: number, used: { bought: Set<number>; sentFree: Set<number> } | undefined, onWall: boolean): boolean {
  return onWall || !!used && (used.bought.has(id) || used.sentFree.has(id));
}


export function seenFilterSwitch(fresh: boolean, hasFan: boolean) {
  if (!fresh && !hasFan) return null;
  if (!fresh) return { label: "Hide seen", title: "Hide content viewed or unlocked by fan, or posted on Creator's feed" };
  return {
    label: "Fresh only",
    title: hasFan
      ? "Only media this fan hasn't bought, wasn't sent free, and isn't on the Creator's feed"
      : "Only media no fan has bought or been sent free, and not on the Creator's feed",
  };
}

export function seenFilterState({
  fresh, hasFan, hideSeen, usageFailed, usageReady, wallFailed, wallReady,
}: {
  fresh: boolean; hasFan: boolean; hideSeen: boolean;
  usageFailed: boolean; usageReady: boolean; wallFailed: boolean; wallReady: boolean;
}) {
  const filterSwitch = seenFilterSwitch(fresh, hasFan);
  const massFresh = fresh && !hasFan && hideSeen;
  const filterUnavailable = massFresh && (usageFailed || wallFailed);
  const filterPending = massFresh && !filterUnavailable && (!usageReady || !wallReady);
  const filterActive = hideSeen && filterSwitch !== null && !filterPending && !filterUnavailable;
  return { filterSwitch, massFresh, filterUnavailable, filterPending, filterActive };
}

export function attachable(id: number, massFresh: boolean, hiddenBySeen: (id: number) => boolean): boolean {
  return !massFresh || !hiddenBySeen(id);
}

export function hiddenBySeenFilter(
  id: number, active: boolean, hasFan: boolean, status: string | null,
  used: Parameters<typeof usedOnAccount>[1], onWall: boolean,
): boolean {
  if (!active) return false;
  return hasFan ? seenByFan(status) : !!used && usedOnAccount(id, used, onWall);
}

import type { QueryClient } from "@tanstack/react-query";

import { readMoneyList } from "@/lib/moneyLists";
import type { NotificationItem } from "@/lib/moneyRailStorage";
import { MONEY_TYPES, notifPath, parseList } from "@/lib/notifText";
import { relay } from "@/lib/relay";

export const CATCHUP_WINDOW_MS = 10 * 60_000;
export const CATCHUP_MIN_GAP_MS = 2 * 60_000;

export function catchupToasts(rows: readonly NotificationItem[], now: number, windowMs = CATCHUP_WINDOW_MS): NotificationItem[] {
  return rows.flatMap((r) => {
    const at = typeof r.createdAt === "string" ? Date.parse(r.createdAt) : NaN;
    if (r.id == null || !Number.isFinite(at) || now - at > windowMs) return [];
    return [{ ...r, fromUser: r.fromUser ?? r.user }];
  });
}

export function catchupDue(last: ReadonlyMap<string, number>, ids: Iterable<string>, now: number): string[] {
  return [...new Set(ids)].filter((id) => now - (last.get(id) ?? -Infinity) >= CATCHUP_MIN_GAP_MS);
}

export async function readCatchup(qc: QueryClient, aid: string): Promise<NotificationItem[]> {
  const lists = await Promise.allSettled([
    ...MONEY_TYPES.map((type) => qc.fetchQuery({
      queryKey: ["notif-list", aid, type], queryFn: ({ signal }) => readMoneyList(aid, type, signal), staleTime: 0,
    })),
    relay.get(notifPath("subscribed"), { accountId: aid, priority: "background" }).then(parseList),
  ]);
  return lists.flatMap((r) => (r.status === "fulfilled" ? r.value : []));
}

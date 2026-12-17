import type { FanBumps } from "@/hooks/rosterBumps";
import type { GroupCount, InboxCount, RosterCount } from "@/hooks/useRosterCounts";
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
): number | null {
  if (!creators.length) return null;
  let sum = 0;
  for (const aid of creators) {
    const { slot, count } = badgeSource(slotOf(aid), counts[aid], picks[aid]);
    const n = typeof slot?.amber === "number" ? slot.amber : count?.owe_reply;
    if (typeof n !== "number") return null;
    sum += n;
  }
  return sum;
}

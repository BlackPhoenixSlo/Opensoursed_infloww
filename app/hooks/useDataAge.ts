"use client";


import { useMemo } from "react";

import { badgeAge, liveMark, sessionGone, type BadgeAge, type LiveMark } from "@/components/chat/dataAge";
import { unreadBadgeSources } from "@/components/chat/unreadBadge";
import { useFreshnessSelect } from "@/hooks/useCreatorFreshness";
import * as ageClock from "@/lib/ageClock";
import { EMPTY_FRESHNESS, of } from "@/lib/creatorFreshness";
import type { AccountMeta } from "@/lib/relay";
import { sessionConnectivity } from "@/lib/sessionConnectivity";

const sameMark = (a: LiveMark | null, b: LiveMark | null) =>
  a === b || (!!a && !!b && a.kind === b.kind && a.text === b.text && a.title === b.title);

export function useLiveMark(
  account: Pick<AccountMeta, "id" | "session_dead_at" | "has_session" | "is_active">,
): LiveMark | null {
  const isDead = !!sessionConnectivity(account)?.dead;
  return useFreshnessSelect(
    (state) => liveMark(of(state, account.id), isDead, Date.now(), ageClock.relayOffset()),
    { same: sameMark, clock: true, server: null },
  );
}

const ageKey = (a: BadgeAge | null) => (a ? `${a.text}\n${a.title}` : null);

export function useUnreadBadgeAge(
  accountIds: readonly string[],
  dead: ReadonlySet<string>,
): BadgeAge | null {
  return useFreshnessSelect(
    (state) => badgeAge(unreadBadgeSources(state ?? EMPTY_FRESHNESS, accountIds), state, dead,
      ageClock.now(), ageClock.relayOffset()),
    { same: (a, b) => ageKey(a) === ageKey(b), clock: true, server: null },
  );
}

export function useGoneIds(accounts: readonly Pick<AccountMeta, "id" | "session_dead_at">[]): ReadonlySet<string> {
  const key = useFreshnessSelect(
    (state) => accounts.filter((a) => sessionGone(a, of(state, a.id))).map((a) => a.id).join(","),
    { server: "" },
  );
  return useMemo(() => new Set(key ? key.split(",") : []), [key]);
}

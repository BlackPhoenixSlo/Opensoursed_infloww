"use client";

import { useCallback, useEffect, useLayoutEffect, useMemo, useState } from "react";

import { readInboxPicks, registerInboxPickGate, useEffectiveInbox } from "@/hooks/useInboxPickGate";
import { chatAccountOf } from "@/lib/chatsCache";
import { INBOX_GROUP_EVENT, pickScopeKeys, withInboxGroup, withInboxGroups, type InboxGroupPicks } from "@/lib/inboxGroupPicks";
import { writeStored } from "@/lib/storageSync";
import type { OFChatItem } from "@/lib/relay";

function savePick(storageKey: string, update: (cur: InboxGroupPicks) => InboxGroupPicks) {
  const cur = readInboxPicks(storageKey);
  const next = update(cur);
  if (next === cur) return;
  writeStored(storageKey, Object.keys(next).length ? JSON.stringify(next) : null, INBOX_GROUP_EVENT);
}

export function useInboxGroup(accountIds: readonly string[]) {
  const key = accountIds.join(",");
  const [selection, setSelection] = useState<{ key: string; picks: InboxGroupPicks }>({ key, picks: {} });
  const { scope, scopeKey, storageKey } = useEffectiveInbox(accountIds, selection.key === key ? selection.picks : undefined);
  useLayoutEffect(() => registerInboxPickGate(accountIds, scope.of), [accountIds, scope.of]);
  if (selection.key !== key) setSelection({ key, picks: {} });
  const writePick = useCallback((update: (cur: InboxGroupPicks) => InboxGroupPicks) => {
    if (storageKey === null) setSelection((prev) => ({ ...prev, picks: update(prev.picks) }));
    else savePick(storageKey, update);
  }, [storageKey]);
  useEffect(() => {
    const { invalid } = scope;
    if (invalid == null) return;
    const clear = (cur: InboxGroupPicks) => cur[scopeKey] === invalid ? withInboxGroup(cur, scopeKey, null) : cur;
    writePick(clear);
  }, [scope.invalid, scopeKey, writePick]);
  const single = accountIds.length === 1 ? accountIds[0] : null;
  const inGroup = useMemo(() => {
    const of = scope.of;
    if (!of) return null;
    return (c: OFChatItem) => {
      const accountId = chatAccountOf(c, single);
      return accountId != null && of(accountId, c.withUser.id);
    };
  }, [scope, single]);
  return {
    groupCount: scope.groupCount,
    group: inGroup ? scope.group : null,
    setGroup: (group: number | null) => {
      writePick((cur) => withInboxGroups(cur, pickScopeKeys(scopeKey, accountIds), group));
    },
    inGroup,
    locked: scope.locked != null,
    pending: scope.pending,
    failed: scope.failed,
    wholeInbox: scope.allLoaded && accountIds.length > 0 && inGroup === null,
  };
}

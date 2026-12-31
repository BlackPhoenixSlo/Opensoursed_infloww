"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

import { refreshInboxGroupStorage, saveInboxGroupPicks, useDisplayedInboxPickGate, useEffectiveInbox } from "@/hooks/useInboxPickGate";
import { chatAccountOf } from "@/lib/chatsCache";
import { withInboxGroups, type InboxGroupPicks } from "@/lib/inboxGroupPicks";
import { pickEveryModel } from "@/lib/splitInbox";
import type { OFChatItem } from "@/lib/relay";

export function useInboxGroup(accountIds: readonly string[]) {
  const key = accountIds.join(",");
  const [selection, setSelection] = useState<{ key: string; picks: InboxGroupPicks }>({ key, picks: {} });
  const { scope, splits, storageKey } = useEffectiveInbox(accountIds, selection.key === key ? selection.picks : undefined);
  useDisplayedInboxPickGate(accountIds, scope.of);
  if (selection.key !== key) setSelection({ key, picks: {} });
  const writePick = useCallback((update: (cur: InboxGroupPicks) => InboxGroupPicks) => {
    if (storageKey === null) setSelection((prev) => ({ ...prev, picks: update(prev.picks) }));
    else saveInboxGroupPicks(storageKey, update);
  }, [storageKey]);
  const configOf = useCallback((accountId: string) => {
    const s = splits.get(accountId);
    return s?.status === "success" ? s.config : null;
  }, [splits]);
  const hasInvalid = Object.keys(scope.invalid).length > 0;
  useEffect(() => {
    if (hasInvalid && storageKey !== null) refreshInboxGroupStorage(storageKey);
  }, [hasInvalid, storageKey]);
  const single = accountIds.length === 1 ? accountIds[0] : null;
  const inGroup = useMemo(() => {
    const of = scope.of;
    if (!of) return null;
    return (c: OFChatItem) => {
      const accountId = chatAccountOf(c, single);
      return accountId != null && of(accountId, c.withUser.id);
    };
  }, [scope, single]);
  const { models } = scope;
  const setGroup = useCallback((group: number | null) => {
    writePick((cur) => withInboxGroups(cur, pickEveryModel(models, group)));
  }, [writePick, models]);
  const setModelGroup = useCallback((accountId: string, group: number | null) => {
    writePick((cur) => withInboxGroups(cur, { [accountId]: group }));
  }, [writePick]);
  return {
    groupCount: scope.groupCount,
    group: inGroup ? scope.group : null,
    custom: inGroup ? scope.custom : false,
    models,
    setGroup,
    setModelGroup,
    inGroup,
    locked: scope.locked,
    pending: scope.pending,
    failed: scope.failed,
    wholeInbox: scope.allLoaded && accountIds.length > 0 && inGroup === null,
    configOf,
  };
}

"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

import { readInboxPicks, useDisplayedInboxPickGate, useEffectiveInbox } from "@/hooks/useInboxPickGate";
import { chatAccountOf } from "@/lib/chatsCache";
import { INBOX_GROUP_EVENT, migrateLegacyPicks, withInboxGroups, type InboxGroupPicks } from "@/lib/inboxGroupPicks";
import type { InboxModel } from "@/lib/splitInbox";
import { writeStored } from "@/lib/storageSync";
import type { OFChatItem } from "@/lib/relay";

function savePick(storageKey: string, update: (cur: InboxGroupPicks) => InboxGroupPicks) {
  const cur = readInboxPicks(storageKey);
  const next = update(migrateLegacyPicks(cur));
  if (next === cur) return;
  writeStored(storageKey, Object.keys(next).length ? JSON.stringify(next) : null, INBOX_GROUP_EVENT);
}

export function pickEveryModel(models: readonly InboxModel[], group: number | null): Record<string, number | null> {
  return Object.fromEntries(models.flatMap((m) => m.locked ? [] : [[
    m.accountId, group != null && (m.groupCount == null || group <= m.groupCount) ? group : null,
  ]]));
}

export function useInboxGroup(accountIds: readonly string[]) {
  const key = accountIds.join(",");
  const [selection, setSelection] = useState<{ key: string; picks: InboxGroupPicks }>({ key, picks: {} });
  const { scope, storageKey } = useEffectiveInbox(accountIds, selection.key === key ? selection.picks : undefined);
  useDisplayedInboxPickGate(accountIds, scope.of);
  if (selection.key !== key) setSelection({ key, picks: {} });
  const writePick = useCallback((update: (cur: InboxGroupPicks) => InboxGroupPicks) => {
    if (storageKey === null) setSelection((prev) => ({ ...prev, picks: update(prev.picks) }));
    else savePick(storageKey, update);
  }, [storageKey]);
  useEffect(() => { writePick((cur) => cur); }, [writePick]);
  const invalidKey = JSON.stringify(scope.invalid);
  useEffect(() => {
    const invalid: Record<string, number> = JSON.parse(invalidKey);
    if (!Object.keys(invalid).length) return;
    const clear = (cur: InboxGroupPicks) => withInboxGroups(cur, Object.fromEntries(
      Object.entries(invalid).flatMap(([aid, g]) => (cur[aid] === g ? [[aid, null]] : []))));
    writePick(clear);
  }, [invalidKey, writePick]);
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
  return {
    groupCount: scope.groupCount,
    group: inGroup ? scope.group : null,
    custom: inGroup ? scope.custom : false,
    models,
    setGroup: (group: number | null) => {
      writePick((cur) => withInboxGroups(cur, pickEveryModel(models, group)));
    },
    setModelGroup: (accountId: string, group: number | null) => {
      writePick((cur) => withInboxGroups(cur, { [accountId]: group }));
    },
    inGroup,
    locked: scope.locked,
    pending: scope.pending,
    failed: scope.failed,
    wholeInbox: scope.allLoaded && accountIds.length > 0 && inGroup === null,
  };
}

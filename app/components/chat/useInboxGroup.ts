"use client";

import { useMemo, useState } from "react";

import { useEmployeeKey } from "@/hooks/useEmployeeKey";
import { useSplitInboxes } from "@/hooks/useSplitInbox";
import { chatAccountOf } from "@/lib/chatsCache";
import { inboxGroupStorageKey, parseInboxGroupPicks, withInboxGroup } from "@/lib/inboxGroupPicks";
import type { OFChatItem } from "@/lib/relay";
import { inboxScope } from "@/lib/splitInbox";
import { readStorage } from "@/lib/storageSync";

function readPicks(storageKey: string | null) {
  try { return parseInboxGroupPicks(readStorage(storageKey)); } catch { return {}; }
}

function savePick(storageKey: string | null, scopeKey: string, group: number | null) {
  if (storageKey === null) return;
  try {
    const cur = readPicks(storageKey);
    const next = withInboxGroup(cur, scopeKey, group);
    if (next === cur) return;
    if (Object.keys(next).length === 0) window.localStorage.removeItem(storageKey);
    else window.localStorage.setItem(storageKey, JSON.stringify(next));
  } catch { }
}

export function useInboxGroup(accountIds: readonly string[]) {
  const { splits } = useSplitInboxes(accountIds);
  const employeeKey = useEmployeeKey();
  const storageKey = employeeKey === null ? null : inboxGroupStorageKey(employeeKey);
  const scopeKey = accountIds.join(",");
  const selectionKey = `${storageKey ?? ""}|${scopeKey}`;
  const [selection, setSelection] = useState<{ selectionKey: string; group: number | null }>(
    () => ({ selectionKey, group: readPicks(storageKey)[scopeKey] ?? null }));
  const picked = selection.selectionKey === selectionKey ? selection.group : null;
  const scope = useMemo(() => inboxScope(splits, picked), [splits, picked]);
  if (selection.selectionKey !== selectionKey) {
    setSelection({ selectionKey, group: readPicks(storageKey)[scopeKey] ?? null });
  } else if (scope.allLoaded && picked != null && picked > scope.groupCount) {
    setSelection({ selectionKey, group: null });
  }
  const group = scope.locked ?? picked;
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
    group: inGroup ? group : null,
    setGroup: (group: number | null) => {
      setSelection({ selectionKey, group });
      savePick(storageKey, scopeKey, group);
    },
    inGroup,
    locked: scope.locked != null,
    pending: scope.pending,
    failed: scope.failed,
    wholeInbox: scope.allLoaded && accountIds.length > 0 && inGroup === null,
  };
}

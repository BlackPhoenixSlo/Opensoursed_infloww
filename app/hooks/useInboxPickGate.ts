"use client";

import { useMemo, useSyncExternalStore } from "react";

import { useEmployeeKey } from "@/hooks/useEmployeeKey";
import { useSplitInboxes } from "@/hooks/useSplitInbox";
import { accountPicks, INBOX_GROUP_EVENT, inboxGroupStorageKey, parseInboxGroupPicks } from "@/lib/inboxGroupPicks";
import { pickedFans } from "@/lib/splitInbox";
import { readStored, subscribeToStorage } from "@/lib/storageSync";

const subscribe = subscribeToStorage(INBOX_GROUP_EVENT);

export function useInboxPickGate(): ReturnType<typeof pickedFans> {
  const employeeKey = useEmployeeKey();
  const key = employeeKey === null ? null : inboxGroupStorageKey(employeeKey);
  const raw = useSyncExternalStore(subscribe, () => readStored(key), () => null);
  const picks = useMemo(() => accountPicks(parseInboxGroupPicks(raw)), [raw]);
  const ids = useMemo(() => Object.keys(picks), [picks]);
  const { splits } = useSplitInboxes(ids);
  return useMemo(() => pickedFans(picks, splits), [picks, splits]);
}

"use client";

import { useContext, useMemo, useSyncExternalStore } from "react";

import { useScope } from "@/contexts/ScopeContext";
import { usePlatformAccounts } from "@/hooks/useAccounts";
import { useEmployeeKey } from "@/hooks/useEmployeeKey";
import { useSplitInboxes } from "@/hooks/useSplitInbox";
import { effectiveModelGroup, ModelGroupIdsContext } from "@/lib/modelGroups";
import { INBOX_GROUP_EVENT, inboxGroupStorageKey, parseInboxGroupPicks, type InboxGroupPicks } from "@/lib/inboxGroupPicks";
import { effectiveInboxScope } from "@/lib/splitInbox";
import { readStored, subscribeToStorage } from "@/lib/storageSync";

const subscribe = subscribeToStorage(INBOX_GROUP_EVENT);
type PickGate = NonNullable<ReturnType<typeof effectiveInboxScope>["of"]>;
const displayedInboxes = new Set<PickGate>();

function scopedGate(ids: readonly string[], of: PickGate | null): PickGate {
  const scoped = new Set(ids);
  return (aid, fanId) => !of || !scoped.has(aid) || of(aid, fanId);
}

export function registerInboxPickGate(ids: readonly string[], of: PickGate | null) {
  const gate = scopedGate(ids, of);
  displayedInboxes.add(gate);
  return () => { displayedInboxes.delete(gate); };
}

export const allowsDisplayedInbox: PickGate = (aid, fanId) => {
  for (const gate of displayedInboxes) if (gate(aid, fanId)) return true;
  return displayedInboxes.size === 0;
};

export function useInboxCreators(): readonly string[] {
  const { scope } = useScope();
  const accounts = usePlatformAccounts();
  return useMemo(() => scope.kind === "model" ? [scope.accountId] : accounts.map((a) => a.id), [scope, accounts]);
}

export function readInboxPicks(storageKey: string | null, raw = readStored(storageKey)): InboxGroupPicks {
  return parseInboxGroupPicks(raw);
}

export function useEffectiveInbox(accountIds: readonly string[], transient?: InboxGroupPicks) {
  const employeeKey = useEmployeeKey();
  const storageKey = employeeKey === null ? null : inboxGroupStorageKey(employeeKey);
  const raw = useSyncExternalStore(subscribe, () => readStored(storageKey), () => null);
  const picks = useMemo(() => storageKey === null && transient ? transient : readInboxPicks(storageKey, raw), [storageKey, transient, raw]);
  const { splits } = useSplitInboxes(accountIds);
  const scopeKey = accountIds.join(",");
  const scope = useMemo(() => effectiveInboxScope(splits, picks, scopeKey), [splits, picks, scopeKey]);
  return { scope, scopeKey, storageKey };
}

export function useInboxNotificationPick() {
  const ids = useInboxCreators();
  const { scopeKey, scope: { of, group } } = useEffectiveInbox(ids);
  const shown = usePlatformAccounts();
  const groupIds = useContext(ModelGroupIdsContext);
  const members = useMemo(() => effectiveModelGroup(shown, groupIds), [shown, groupIds]);
  const allows = useMemo<PickGate>(() => {
    const gate = scopedGate(ids, of);
    return members === null ? gate : (aid, fanId) => members.has(aid) && gate(aid, fanId);
  }, [ids, of, members]);
  return { allows, scopeKey, group };
}

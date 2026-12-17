"use client";

import { useLayoutEffect, useMemo } from "react";

import { useModelGroupMember } from "@/contexts/ModelGroupContext";
import { useScope } from "@/contexts/ScopeContext";
import { usePlatformAccounts } from "@/hooks/useAccounts";
import { useEmployeeKey } from "@/hooks/useEmployeeKey";
import { useSplitInboxes } from "@/hooks/useSplitInbox";
import { cellMode } from "@/lib/cellFlag";
import type { FanId } from "@/lib/fanId";
import {
  INBOX_GROUP_EVENT, inboxGroupStorageKey, readInboxPicks, type InboxGroupPicks,
} from "@/lib/inboxGroupPicks";
import { effectiveInboxScope } from "@/lib/splitInbox";
import { createKeyedStorage, writeStored } from "@/lib/storageSync";

const inboxGroupStore = createKeyedStorage(INBOX_GROUP_EVENT);

export function refreshInboxGroupStorage(key: string): string | null {
  return inboxGroupStore.refresh(key);
}

export function useInboxGroupPicksRaw(storageKey: string | null): string | null {
  return inboxGroupStore.useRaw(storageKey);
}

export function saveInboxGroupPicks(storageKey: string, update: (cur: InboxGroupPicks) => InboxGroupPicks): void {
  const cur = readInboxPicks(storageKey, inboxGroupStore.refresh(storageKey));
  const next = update(cur);
  if (next === cur) return;
  writeStored(storageKey, Object.keys(next).length ? JSON.stringify(next) : null, INBOX_GROUP_EVENT);
}
type PickGate = NonNullable<ReturnType<typeof effectiveInboxScope>["of"]>;
type ModelGroupPickGate = (aid: string, fanId: FanId | null | undefined) => boolean;
const displayedInboxes = new Set<ModelGroupPickGate>();

function scopedGate(ids: readonly string[], of: PickGate | null): PickGate {
  const scoped = new Set(ids);
  return (aid, fanId) => !of || !scoped.has(aid) || of(aid, fanId);
}

function registerInboxPickGate(gate: ModelGroupPickGate) {
  displayedInboxes.add(gate);
  return () => { displayedInboxes.delete(gate); };
}

export const allowsDisplayedInbox: ModelGroupPickGate = (aid, fanId) => {
  for (const gate of displayedInboxes) if (gate(aid, fanId)) return true;
  return displayedInboxes.size === 0;
};

export function useInboxCreators(forcedAccountId?: string | null): readonly string[] {
  const { scope } = useScope();
  const accounts = usePlatformAccounts(undefined, cellMode());
  return useMemo(
    () => (forcedAccountId ? [forcedAccountId] : scope.kind === "model" ? [scope.accountId] : accounts.map((a) => a.id)),
    [forcedAccountId, scope, accounts],
  );
}

export function useStoredInboxPicks(): InboxGroupPicks {
  const employeeKey = useEmployeeKey();
  const storageKey = employeeKey === null ? null : inboxGroupStorageKey(employeeKey);
  const raw = inboxGroupStore.useRaw(storageKey);
  return useMemo(() => readInboxPicks(storageKey, raw), [storageKey, raw]);
}

export function useEffectiveInbox(accountIds: readonly string[], transient?: InboxGroupPicks) {
  const employeeKey = useEmployeeKey();
  const storageKey = employeeKey === null ? null : inboxGroupStorageKey(employeeKey);
  const raw = inboxGroupStore.useRaw(storageKey);
  const picks = useMemo(
    () => storageKey === null && transient ? transient : readInboxPicks(storageKey, raw),
    [storageKey, transient, raw],
  );
  const { splits } = useSplitInboxes(accountIds);
  const scope = useMemo(() => effectiveInboxScope(splits, picks), [splits, picks]);
  return { scope, splits, scopeKey: accountIds.join(","), storageKey };
}

function useModelGroupPickGate(
  ids: readonly string[],
  of: PickGate | null,
  forcedAccountId?: string | null,
): ModelGroupPickGate {
  const isMember = useModelGroupMember();
  return useMemo(() => {
    const gate = scopedGate(ids, of);
    return (aid, fanId) => (aid === forcedAccountId || isMember(aid)) && (fanId == null || gate(aid, fanId));
  }, [ids, of, isMember, forcedAccountId]);
}

export function useDisplayedInboxPickGate(ids: readonly string[], of: PickGate | null) {
  const allows = useModelGroupPickGate(ids, of);
  useLayoutEffect(() => registerInboxPickGate(allows), [allows]);
}

export function useInboxNotificationPick(forcedAccountId?: string | null) {
  const ids = useInboxCreators(forcedAccountId);
  const { scopeKey, scope: { of, pickKey } } = useEffectiveInbox(ids);
  return { allows: useModelGroupPickGate(ids, of, forcedAccountId), scopeKey, pickKey };
}

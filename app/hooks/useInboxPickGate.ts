"use client";

import { useLayoutEffect, useMemo, useSyncExternalStore } from "react";

import { useModelGroupMember } from "@/contexts/ModelGroupContext";
import { useScope } from "@/contexts/ScopeContext";
import { usePlatformAccounts } from "@/hooks/useAccounts";
import { useEmployeeKey } from "@/hooks/useEmployeeKey";
import { useSplitInboxes } from "@/hooks/useSplitInbox";
import { cellMode } from "@/lib/cellFlag";
import type { FanId } from "@/lib/fanId";
import {
  INBOX_GROUP_EVENT, inboxGroupStorageKey, migrateLegacyPicks, parseInboxGroupPicks, type InboxGroupPicks,
} from "@/lib/inboxGroupPicks";
import { effectiveInboxScope } from "@/lib/splitInbox";
import { readStored, subscribeToStorage } from "@/lib/storageSync";

const subscribe = subscribeToStorage(INBOX_GROUP_EVENT);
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

export function useInboxCreators(): readonly string[] {
  const { scope } = useScope();
  const accounts = usePlatformAccounts(undefined, cellMode());
  return useMemo(() => scope.kind === "model" ? [scope.accountId] : accounts.map((a) => a.id), [scope, accounts]);
}

export function readInboxPicks(storageKey: string | null, raw = readStored(storageKey)): InboxGroupPicks {
  return migrateLegacyPicks(parseInboxGroupPicks(raw));
}

export function useEffectiveInbox(accountIds: readonly string[], transient?: InboxGroupPicks) {
  const employeeKey = useEmployeeKey();
  const storageKey = employeeKey === null ? null : inboxGroupStorageKey(employeeKey);
  const raw = useSyncExternalStore(subscribe, () => readStored(storageKey), () => null);
  const picks = useMemo(
    () => storageKey === null && transient ? transient : readInboxPicks(storageKey, raw),
    [storageKey, transient, raw],
  );
  const { splits } = useSplitInboxes(accountIds);
  const scope = useMemo(() => effectiveInboxScope(splits, picks), [splits, picks]);
  return { scope, scopeKey: accountIds.join(","), storageKey };
}

function useModelGroupPickGate(ids: readonly string[], of: PickGate | null): ModelGroupPickGate {
  const isMember = useModelGroupMember();
  return useMemo(() => {
    const gate = scopedGate(ids, of);
    return (aid, fanId) => isMember(aid) && (fanId == null || gate(aid, fanId));
  }, [ids, of, isMember]);
}

export function useDisplayedInboxPickGate(ids: readonly string[], of: PickGate | null) {
  const allows = useModelGroupPickGate(ids, of);
  useLayoutEffect(() => registerInboxPickGate(allows), [allows]);
}

export function useInboxNotificationPick() {
  const ids = useInboxCreators();
  const { scopeKey, scope: { of, pickKey } } = useEffectiveInbox(ids);
  return { allows: useModelGroupPickGate(ids, of), scopeKey, pickKey };
}

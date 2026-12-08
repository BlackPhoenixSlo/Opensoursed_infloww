"use client";

import { useCallback, useEffect, useMemo, useState, useSyncExternalStore, type ReactNode } from "react";

import { useScope, type Scope } from "@/contexts/ScopeContext";
import { useAccounts, useUngroupedPlatformAccounts } from "@/hooks/useAccounts";
import { useEmployeeKey } from "@/hooks/useEmployeeKey";
import { useIsDesktop } from "@/hooks/useIsDesktop";
import {
  activeModelGroup, everyCreator, inModelGroup, MODEL_GROUP_EVENT, ModelGroupsContext, modelGroupStorageKey, parseModelGroups,
  withActiveModelGroup, withModelGroup, withoutModelGroup, type ModelGroup, type ModelGroups, type ModelGroupsHandle,
} from "@/lib/modelGroups";
import { readStored, subscribeToStorage, writeStored } from "@/lib/storageSync";

export { useModelGroups, useModelGroupMember, type ModelGroupsHandle } from "@/lib/modelGroups";

const subscribe = subscribeToStorage(MODEL_GROUP_EVENT);

function fits(group: ModelGroup | null, scope: Scope) {
  return group === null || scope.kind === "all" || group.accountIds.includes(scope.accountId);
}

export function ModelGroupProvider({ children }: { children: ReactNode }) {
  const desktop = useIsDesktop();
  const employeeKey = useEmployeeKey();
  const storageKey = employeeKey === null ? null : modelGroupStorageKey(employeeKey);
  const raw = useSyncExternalStore(subscribe, () => readStored(storageKey), () => null);
  const store = useMemo(() => parseModelGroups(raw), [raw]);
  const saved = activeModelGroup(store);
  const roster = useUngroupedPlatformAccounts(true);
  const rosterPending = useAccounts().isPending;
  const [revealed, setRevealed] = useState<{ storageKey: string | null; groupId: string } | null>(null);
  const { scope, setScope } = useScope();
  useEffect(() => {
    if (scope.kind === "model") setRevealed(null);
  }, [scope.kind]);

  const update = useCallback((change: (prev: ModelGroups) => ModelGroups) => {
    if (storageKey === null) return;
    const prev = parseModelGroups(readStored(storageKey));
    const next = change(prev);
    if (next !== prev) writeStored(storageKey, JSON.stringify(next), MODEL_GROUP_EVENT);
  }, [storageKey]);

  const activate = useCallback((group: ModelGroup | null) => {
    setRevealed(null);
    if (!fits(group, scope)) setScope({ kind: "all" });
  }, [scope, setScope]);

  const pick = useCallback((id: string | null) => {
    const group = parseModelGroups(readStored(storageKey)).groups.find((g) => g.id === id) ?? null;
    activate(group);
    update((s) => withActiveModelGroup(s, id));
  }, [activate, storageKey, update]);

  const save = useCallback((group: ModelGroup, { activate: shouldActivate }: { activate: boolean }) => {
    if (shouldActivate) activate(group);
    update((s) => {
      const next = withModelGroup(s, group);
      return shouldActivate ? withActiveModelGroup(next, group.id) : next;
    });
  }, [activate, update]);
  const remove = useCallback((id: string) => update((s) => withoutModelGroup(s, id)), [update]);

  const reveal = useCallback((accountId: string) => {
    if (desktop && scope.kind === "all" && saved && !fits(saved, { kind: "model", accountId })) {
      setRevealed({ storageKey, groupId: saved.id });
    }
  }, [desktop, scope.kind, saved, storageKey]);

  const active = desktop && saved
    && !(revealed?.storageKey === storageKey && revealed.groupId === saved.id)
    && fits(saved, scope)
    ? saved : null;
  const savedIds = useMemo(() => active ? new Set(active.accountIds) : null, [active]);
  const ids = useMemo(() => savedIds === null || rosterPending
    ? savedIds
    : new Set(inModelGroup(roster, savedIds).map((account) => account.id)), [roster, rosterPending, savedIds]);
  const scopedId = scope.kind === "model" ? scope.accountId : null;
  const includes = useMemo(() => ids === null ? everyCreator : (id: string) => id === scopedId || ids.has(id), [ids, scopedId]);
  const empty = !rosterPending && ids?.size === 0;
  const handle = useMemo<ModelGroupsHandle>(() => ({
    groups: store.groups, active, roster, rosterPending, empty, includes, ready: storageKey !== null, pick, save, remove, reveal,
  }), [store, active, roster, rosterPending, empty, includes, storageKey, pick, save, remove, reveal]);

  return <ModelGroupsContext.Provider value={handle}>{children}</ModelGroupsContext.Provider>;
}

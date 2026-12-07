"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useSyncExternalStore, type ReactNode } from "react";

import { useScope } from "@/contexts/ScopeContext";
import { useEmployeeKey } from "@/hooks/useEmployeeKey";
import { useIsDesktop } from "@/hooks/useIsDesktop";
import {
  activeModelGroup, MODEL_GROUP_EVENT, ModelGroupIdsContext, modelGroupStorageKey, parseModelGroups,
  withActiveModelGroup, withModelGroup, withoutModelGroup, type ModelGroup, type ModelGroups,
} from "@/lib/modelGroups";
import { readStored, subscribeToStorage, writeStored } from "@/lib/storageSync";

const subscribe = subscribeToStorage(MODEL_GROUP_EVENT);

export interface ModelGroupsHandle {
  groups: ModelGroup[];
  active: ModelGroup | null;
  ready: boolean;
  pick: (id: string | null) => void;
  save: (group: ModelGroup) => void;
  remove: (id: string) => void;
  reveal: (accountId: string) => void;
}

const ModelGroupsContext = createContext<ModelGroupsHandle | null>(null);

export function useModelGroups(): ModelGroupsHandle | null {
  return useContext(ModelGroupsContext);
}

export function ModelGroupProvider({ children }: { children: ReactNode }) {
  const desktop = useIsDesktop();
  const employeeKey = useEmployeeKey();
  const storageKey = employeeKey === null ? null : modelGroupStorageKey(employeeKey);
  const raw = useSyncExternalStore(subscribe, () => readStored(storageKey), () => null);
  const store = useMemo(() => parseModelGroups(raw), [raw]);
  const active = activeModelGroup(store);
  const { scope, setScope } = useScope();

  const update = useCallback((change: (prev: ModelGroups) => ModelGroups) => {
    if (storageKey === null) return;
    const prev = parseModelGroups(readStored(storageKey));
    const next = change(prev);
    if (next !== prev) writeStored(storageKey, JSON.stringify(next), MODEL_GROUP_EVENT);
  }, [storageKey]);

  const pick = useCallback((id: string | null) => {
    const group = parseModelGroups(readStored(storageKey)).groups.find((g) => g.id === id);
    if (group && scope.kind === "model" && !group.accountIds.includes(scope.accountId)) setScope({ kind: "all" });
    update((s) => withActiveModelGroup(s, id));
  }, [storageKey, scope, setScope, update]);

  const save = useCallback((group: ModelGroup) => update((s) => withModelGroup(s, group)), [update]);
  const remove = useCallback((id: string) => update((s) => withoutModelGroup(s, id)), [update]);

  const reveal = useCallback((accountId: string) => {
    if (!desktop) return;
    update((s) => {
      const group = activeModelGroup(s);
      return group && !group.accountIds.includes(accountId) ? withActiveModelGroup(s, null) : s;
    });
  }, [desktop, update]);

  // Only a scope change reveals: another window picking a group must not be undone by this window's scope.
  const scopeId = scope.kind === "model" ? scope.accountId : null;
  const revealed = useRef<string | null | undefined>(undefined);
  useEffect(() => {
    if (!desktop || storageKey === null || revealed.current === scopeId) return;
    revealed.current = scopeId;
    if (scopeId !== null) reveal(scopeId);
  }, [desktop, storageKey, scopeId, reveal]);

  const ids = useMemo(() => (desktop && active ? new Set(active.accountIds) : null), [desktop, active]);
  const handle = useMemo<ModelGroupsHandle>(() => ({
    groups: store.groups, active, ready: storageKey !== null, pick, save, remove, reveal,
  }), [store, active, storageKey, pick, save, remove, reveal]);

  return (
    <ModelGroupsContext.Provider value={handle}>
      <ModelGroupIdsContext.Provider value={ids}>{children}</ModelGroupIdsContext.Provider>
    </ModelGroupsContext.Provider>
  );
}

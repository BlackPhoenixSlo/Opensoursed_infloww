import { createContext, useContext } from "react";

import type { AccountMeta } from "./relay";
import { keptPrincipalKey } from "./principalKey";

export type ModelGroup = { id: string; name: string; accountIds: string[] };
export type ModelGroups = { groups: ModelGroup[]; active: string | null };

const STORAGE_PREFIX = "chatterly:modelGroups:";
export const MODEL_GROUP_EVENT = "chatterly-model-groups-change";
export const NO_MODEL_GROUPS: ModelGroups = { groups: [], active: null };

export const modelGroupStorageKey = (employeeKey: string) => STORAGE_PREFIX + employeeKey;

export const isResolvedModelGroupKey = keptPrincipalKey(STORAGE_PREFIX);

export interface ModelGroupsHandle {
  groups: ModelGroup[];
  active: ModelGroup | null;
  roster: AccountMeta[];
  rosterPending: boolean;
  empty: boolean;
  includes: (accountId: string) => boolean;
  ready: boolean;
  pick: (id: string | null) => void;
  save: (group: ModelGroup, options: { activate: boolean }) => void;
  remove: (id: string) => void;
}

export const ModelGroupsContext = createContext<ModelGroupsHandle | null>(null);
export const everyCreator = () => true;

export function useModelGroups(): ModelGroupsHandle | null {
  return useContext(ModelGroupsContext);
}

export function useModelGroupMember(): (accountId: string) => boolean {
  return useModelGroups()?.includes ?? everyCreator;
}

function isGroup(v: unknown): v is ModelGroup {
  if (typeof v !== "object" || v === null) return false;
  const { id, name, accountIds } = v as Record<string, unknown>;
  return typeof id === "string" && typeof name === "string"
    && Array.isArray(accountIds) && accountIds.every((a) => typeof a === "string");
}

export function parseModelGroups(raw: string | null): ModelGroups {
  if (!raw) return NO_MODEL_GROUPS;
  let v: unknown;
  try { v = JSON.parse(raw); } catch { return NO_MODEL_GROUPS; }
  if (typeof v !== "object" || v === null || !Array.isArray((v as ModelGroups).groups)) return NO_MODEL_GROUPS;
  const groups = (v as ModelGroups).groups.filter(isGroup);
  const active = (v as ModelGroups).active;
  return { groups, active: typeof active === "string" && groups.some((g) => g.id === active) ? active : null };
}

export function withModelGroup(store: ModelGroups, group: ModelGroup): ModelGroups {
  const at = store.groups.findIndex((g) => g.id === group.id);
  const groups = at < 0 ? [...store.groups, group] : store.groups.map((g, i) => (i === at ? group : g));
  return { ...store, groups };
}

export function withoutModelGroup(store: ModelGroups, id: string): ModelGroups {
  return { groups: store.groups.filter((g) => g.id !== id), active: store.active === id ? null : store.active };
}

export function withActiveModelGroup(store: ModelGroups, id: string | null): ModelGroups {
  if (id !== null && !store.groups.some((g) => g.id === id)) return store;
  return store.active === id ? store : { ...store, active: id };
}

export function activeModelGroup(store: ModelGroups): ModelGroup | null {
  return store.groups.find((g) => g.id === store.active) ?? null;
}

export function groupIncludes(ids: ReadonlySet<string> | null, scopedId: string | null): (accountId: string) => boolean {
  return ids === null ? everyCreator : (id) => id === scopedId || ids.has(id);
}

export function inModelGroup<T extends { id: string }>(accounts: T[], ids: ReadonlySet<string> | null): T[] {
  return ids === null ? accounts : accounts.filter((a) => ids.has(a.id));
}

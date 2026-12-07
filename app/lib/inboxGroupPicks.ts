import { keptPrincipalKey } from "./principalKey";

export type InboxGroupPicks = Readonly<Record<string, number>>;

const STORAGE_PREFIX = "chatterly:inboxGroup:";
export const INBOX_GROUP_EVENT = "chatterly-inbox-group-change";

export const inboxGroupStorageKey = (employeeKey: string) => STORAGE_PREFIX + employeeKey;

export const isResolvedInboxGroupKey = keptPrincipalKey(STORAGE_PREFIX);

const isGroup = (n: unknown): n is number => Number.isInteger(n) && (n as number) >= 1;

export function parseInboxGroupPicks(raw: string | null): InboxGroupPicks {
  if (!raw) return {};
  let v: unknown;
  try { v = JSON.parse(raw); } catch { return {}; }
  if (!v || typeof v !== "object" || Array.isArray(v)) return {};
  return Object.fromEntries(Object.entries(v).filter(([, g]) => isGroup(g)));
}

export function withInboxGroup(picks: InboxGroupPicks, scopeKey: string, group: number | null): InboxGroupPicks {
  if (group === null || !isGroup(group)) {
    if (!(scopeKey in picks)) return picks;
    const next = { ...picks };
    delete next[scopeKey];
    return next;
  }
  return picks[scopeKey] === group ? picks : { ...picks, [scopeKey]: group };
}

export function pickScopeKeys(scopeKey: string, accountIds: readonly string[]): readonly string[] {
  return accountIds.length > 1 ? [scopeKey, ...accountIds] : [scopeKey];
}

export function withInboxGroups(picks: InboxGroupPicks, scopeKeys: readonly string[], group: number | null): InboxGroupPicks {
  return scopeKeys.reduce((cur, key) => withInboxGroup(cur, key, group), picks);
}

export function accountPicks(picks: InboxGroupPicks): InboxGroupPicks {
  return Object.fromEntries(Object.entries(picks).filter(([key]) => !key.includes(",")));
}

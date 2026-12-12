import { keptPrincipalKey } from "./principalKey";
import { readStored } from "./storageSync";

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

export function withInboxGroups(picks: InboxGroupPicks, updates: Readonly<Record<string, number | null>>): InboxGroupPicks {
  return Object.entries(updates).reduce((cur, [key, group]) => withInboxGroup(cur, key, group), picks);
}

export function readInboxPicks(storageKey: string | null, raw = readStored(storageKey)): InboxGroupPicks {
  return migrateLegacyPicks(parseInboxGroupPicks(raw));
}

export function migrateLegacyPicks(picks: InboxGroupPicks): InboxGroupPicks {
  const legacy = Object.keys(picks).filter((key) => key.includes(","));
  if (!legacy.length) return picks;
  const next: Record<string, number> = { ...picks };
  for (const key of legacy) {
    const ids = key.split(",").filter(Boolean);
    if (!ids.some((aid) => Object.hasOwn(picks, aid))) for (const aid of ids) next[aid] ??= picks[key];
    delete next[key];
  }
  return next;
}

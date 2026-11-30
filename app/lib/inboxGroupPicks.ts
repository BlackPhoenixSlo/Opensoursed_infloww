export type InboxGroupPicks = Readonly<Record<string, number>>;

export const inboxGroupStorageKey = (employeeKey: string) => `chatterly:inboxGroup:${employeeKey}`;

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

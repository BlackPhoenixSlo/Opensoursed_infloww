import type { Query, QueryClient } from "@tanstack/react-query";

const DATES = ["start", "end", "startDate", "endDate"];

export const selectionOf = (p: { key?: string; startApi?: string }): string =>
  (p.key?.[0] === "m" ? `${p.key}@${(p.startApi ?? "").slice(0, 7)}` : p.key ?? "");

export function lastGoodKey(accountId: string | null, period: string, route: string | null): string | null {
  if (!accountId || !route) return null;
  const [path, query = ""] = route.split("?");
  const q = new URLSearchParams(query);
  if (path.endsWith("/streaks")) q.set("month", (q.get("start") ?? "").slice(0, 7));
  for (const d of DATES) q.delete(d);
  if (!Number(q.get("offset"))) q.delete("marker");
  q.sort();
  return `${accountId}|${period}|${path}?${q}`;
}

export function shownFor(
  qc: QueryClient, accountId: string | null, selection: string, route: string | null,
  r: { data: unknown; failed: boolean; at: number; permanent?: boolean },
  project?: (raw: unknown) => unknown,
): { data: unknown; asOf: number | null } {
  if (!r.failed) return { data: r.data, asOf: null };
  const key = lastGoodKey(accountId, selection, route);
  const hit = (q: Query) =>
    (project ? q.queryKey[3] === "pages" : q.queryKey.length === 3) &&
    q.meta?.selection === selection && typeof q.queryKey[2] === "string" && lastGoodKey(accountId, selection, q.queryKey[2]) === key;
  if (r.permanent) {
    if (accountId && key) qc.removeQueries({ queryKey: ["of-mirror-data", accountId], predicate: (q) => hit(q) && q.queryKey[2] !== route });
    return { data: undefined, asOf: null };
  }
  if (r.data !== undefined) return { data: r.data, asOf: r.at };
  if (!accountId || !key) return { data: undefined, asOf: null };
  let best: { data: unknown; asOf: number } | undefined;
  for (const q of qc.getQueryCache().findAll({ queryKey: ["of-mirror-data", accountId] })) {
    if (!hit(q) || !q.state.dataUpdatedAt || q.state.data === undefined) continue;
    const data = project ? project(q.state.data) : q.state.data;
    if (data !== undefined && (!best || q.state.dataUpdatedAt > best.asOf)) best = { data, asOf: q.state.dataUpdatedAt };
  }
  return best ?? { data: undefined, asOf: null };
}

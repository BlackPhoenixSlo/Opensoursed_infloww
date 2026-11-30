import type { CellMap } from "@/lib/cellInbox";

export type RelayPart<T> =
  | { cell: string | null; control: boolean; ok: true; value: T }
  | { cell: string | null; control: boolean; ok: false; error: unknown };

export type Tagged<R> = R & { cell: string | null };

export interface Merged<T> { value: T; missing: string[] }

export const AUDIT_LIMIT_MAX = 500;

export function relaysOf(m: CellMap): string[] {
  return [...new Set([...(m.control ? [m.control] : []), ...m.cells])];
}

export interface Answer<T> { cell: string | null; control: boolean; value: T }

export function answered<T>(parts: readonly RelayPart<T>[]): Answer<T>[] {
  const ok = parts.flatMap((p) => (p.ok ? [{ cell: p.cell, control: p.control, value: p.value }] : []));
  if (!ok.length) {
    const failed = parts.find((p) => !p.ok);
    throw failed && !failed.ok ? failed.error : new Error("No Relay answered");
  }
  return ok;
}

export function missingCells(parts: readonly RelayPart<unknown>[]): string[] {
  return parts.flatMap((p) => (!p.ok && p.cell ? [p.cell] : []));
}

export function settleAll(parts: readonly RelayPart<unknown>[]): void {
  answered(parts);
  const missing = missingCells(parts);
  if (missing.length) throw new Error(`Not saved on ${missing.join(", ")}: try again`);
}

function tagged<R>(ok: { cell: string | null; value: R[] }[], newestFirst?: (r: R) => string | null): Tagged<R>[] {
  const rows = ok.flatMap(({ cell, value }) => value.map((r) => ({ ...r, cell })));
  if (ok.length < 2 || !newestFirst) return rows;
  return rows.sort((a, b) => (newestFirst(b) ?? "").localeCompare(newestFirst(a) ?? ""));
}

export interface ErrorList<R> { count: number; since_hours: number; list: R[] }

export function mergeErrors<R extends { occurred_at: string }>(parts: readonly RelayPart<ErrorList<R>>[]):
  Merged<ErrorList<Tagged<R>>> {
  const ok = answered(parts);
  return {
    value: {
      count: ok.reduce((n, p) => n + p.value.count, 0),
      since_hours: ok[0].value.since_hours,
      list: tagged(ok.map((p) => ({ cell: p.cell, value: p.value.list })), (r) => r.occurred_at),
    },
    missing: missingCells(parts),
  };
}

export interface AutomationsResp<A> { accounts: A[]; mismatch_count: number }

export function mergeAutomations<A>(parts: readonly RelayPart<AutomationsResp<A>>[]): Merged<AutomationsResp<Tagged<A>>> {
  const ok = answered(parts);
  return {
    value: {
      accounts: tagged(ok.map((p) => ({ cell: p.cell, value: p.value.accounts }))),
      mismatch_count: ok.reduce((n, p) => n + p.value.mismatch_count, 0),
    },
    missing: missingCells(parts),
  };
}

export interface RunsResp<R, J> { runs: R[]; jobs: J[] }

export function mergeRuns<R extends { started_at: string | null }, J extends { run_at: string | null }>(
  parts: readonly RelayPart<RunsResp<R, J>>[],
): Merged<RunsResp<Tagged<R>, Tagged<J>>> {
  const ok = answered(parts);
  return {
    value: {
      runs: tagged(ok.map((p) => ({ cell: p.cell, value: p.value.runs })), (r) => r.started_at),
      jobs: tagged(ok.map((p) => ({ cell: p.cell, value: p.value.jobs })), (j) => j.run_at),
    },
    missing: missingCells(parts),
  };
}

export function partsOf<T>(parts: readonly RelayPart<T>[]): Merged<Answer<T>[]> {
  return { value: answered(parts), missing: missingCells(parts) };
}

export interface AuditPage<A> { actions: A[]; limit: number; offset: number }

export function auditAcross(query: string, offset: number, page: number): string {
  const qs = new URLSearchParams(query);
  qs.set("offset", "0");
  qs.set("limit", String(Math.min(offset + page, AUDIT_LIMIT_MAX)));
  return qs.toString();
}

export function mergeAudit<A extends { at: string | null }>(parts: readonly RelayPart<AuditPage<A>>[], offset: number,
  page: number): Merged<AuditPage<Tagged<A>>> {
  const ok = answered(parts);
  const all = tagged(ok.map((p) => ({ cell: p.cell, value: p.value.actions })), (a) => a.at);
  return { value: { actions: all.slice(offset, offset + page), limit: page, offset }, missing: missingCells(parts) };
}

const byText = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);

export interface KeyStatusRow { user_id: string; username: string; accounts: number; live_accounts: number; blocked_accounts: number }

export function mergeKeyStatus<R extends KeyStatusRow>(parts: readonly RelayPart<{ agencies: R[] }>[]): Merged<{ agencies: R[] }> {
  const ok = answered(parts);
  const missing = missingCells(parts);
  if (ok.length === 1) return { value: ok[0].value, missing };
  const by = new Map<string, R>();
  for (const { value } of ok) {
    for (const r of value.agencies) {
      const was = by.get(r.user_id);
      if (!was) by.set(r.user_id, { ...r });
      else {
        was.accounts += r.accounts;
        was.live_accounts += r.live_accounts;
        was.blocked_accounts += r.blocked_accounts;
      }
    }
  }
  const agencies = [...by.values()].sort((a, b) => b.live_accounts - a.live_accounts
    || b.blocked_accounts - a.blocked_accounts || b.accounts - a.accounts
    || byText(a.username.toLowerCase(), b.username.toLowerCase()));
  return { value: { agencies }, missing };
}

interface Grant { account_id: string; nickname: string | null }

export function mergeGrants<G extends Grant>(parts: readonly RelayPart<{ granted: G[]; available: G[] }>[]):
  Merged<{ granted: G[]; available: G[] }> {
  const ok = answered(parts);
  const missing = missingCells(parts);
  if (ok.length === 1) return { value: ok[0].value, missing };
  const granted = new Map<string, G>();
  const available = new Map<string, G>();
  for (const { value } of ok) for (const g of value.granted) granted.set(g.account_id, g);
  for (const { value } of ok) for (const g of value.available) if (!granted.has(g.account_id)) available.set(g.account_id, g);
  const sorted = (m: Map<string, G>) => [...m.values()].sort((a, b) =>
    byText((a.nickname || a.account_id).toLowerCase(), (b.nickname || b.account_id).toLowerCase()));
  return { value: { granted: sorted(granted), available: sorted(available) }, missing };
}

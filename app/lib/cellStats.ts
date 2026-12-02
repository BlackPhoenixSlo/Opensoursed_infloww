import type { ReferralsResp } from "@/hooks/useReferrals";
import type { EmployeeSalesPoint, PerEmployeeResp, PerEmployeeRow, PerModelResp } from "@/hooks/useStats";
import { cellMode } from "@/lib/cellFlag";
import { eachCell } from "@/lib/cellMap";
import { relay, type RelayContext } from "@/lib/relay";

export function acrossCells<T>(path: string, merge: (parts: T[]) => T, options?: RelayContext & { exclude?: boolean }): Promise<T> {
  const { exclude, ...ctx } = options ?? {};
  if (!cellMode()) return relay.get<T>(path, options && ctx);
  return eachCell((cell, signal) => relay.get<T>(path, { ...ctx, cellId: cell }, signal), { exclude }).then(merge);
}

export function mergeReferrals(parts: ReferralsResp[]): ReferralsResp {
  return { rows: parts.flatMap((p) => p.rows ?? []), unavailable: parts.flatMap((p) => p.unavailable ?? []) };
}

type EmployeeParts = PerEmployeeResp & { series?: EmployeeSalesPoint[] };

export function mergePerEmployee<T extends EmployeeParts>(parts: T[]): T {
  const byEmployee = new Map<number | null, PerEmployeeRow>();
  for (const p of parts) {
    for (const e of p.employees ?? []) {
      const was = byEmployee.get(e.employee_id);
      if (!was) {
        byEmployee.set(e.employee_id, { ...e, revenue_by_kind: { ...e.revenue_by_kind } });
        continue;
      }
      was.display_name ??= e.display_name;
      was.messages_sent += e.messages_sent;
      was.ppv_conversions += e.ppv_conversions;
      was.revenue_cents += e.revenue_cents;
      was.revenue_by_kind = { ppv: was.revenue_by_kind.ppv + e.revenue_by_kind.ppv, tip: was.revenue_by_kind.tip + e.revenue_by_kind.tip };
      if (e.per_account) {
        was.per_account = [...(was.per_account ?? []), ...e.per_account].sort((a, b) => b.revenue_cents - a.revenue_cents);
      }
    }
  }
  const out = {
    ...parts[0],
    employees: [...byEmployee.values()].sort((a, b) => b.revenue_cents - a.revenue_cents),
    attribution_fallback: parts.find((p) => p.attribution_fallback)?.attribution_fallback ?? null,
  } as T;
  if (!parts.length || parts.some((p) => p.series)) {
    const days = new Map<string, EmployeeSalesPoint>();
    for (const pt of parts.flatMap((p) => p.series ?? [])) {
      const was = days.get(pt.start);
      days.set(pt.start, was ? {
        start: pt.start, revenue_cents: was.revenue_cents + pt.revenue_cents,
        messages_cents: was.messages_cents + pt.messages_cents, tips_cents: was.tips_cents + pt.tips_cents,
      } : { ...pt });
    }
    out.series = [...days.values()].sort((a, b) => a.start.localeCompare(b.start));
  }
  return out;
}

const ACTIVE_SUBS_RANK = ["subscription_expires_at", "transactions_31d"];

export function mergePerModel(parts: PerModelResp[]): PerModelResp {
  const sources = parts.map((p) => p.active_subs_source);
  return {
    from: parts[0]?.from ?? null,
    to: parts[0]?.to ?? null,
    active_subs_source: ACTIVE_SUBS_RANK.find((s) => sources.includes(s)) ?? "unavailable",
    per_model: parts.flatMap((p) => p.per_model ?? []).sort((a, b) => b.total_revenue_cents - a.total_revenue_cents),
  };
}

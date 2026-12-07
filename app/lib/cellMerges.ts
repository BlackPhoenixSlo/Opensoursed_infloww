import type { RosterCountsResp } from "@/hooks/useRosterCounts";
import type {
  ChattingSeriesFigures, ChattingSeriesPoint, ChattingSeriesResp, ChattingStatsResp, ChattingStatsRow,
  CoverageResp, IngestHealthResp, IngestTier, SalesNeedingAttributionResp, UnattributedRecentResp,
} from "@/hooks/useStats";
import type { Gran } from "@/components/stats/chart";
import { otherSubtotalList, subtotalsOf } from "@/lib/format";
import type { LiveRev, ProxyHealth, ProxyMeta } from "@/lib/relayTypes";

function pyRound1(x: number): number {
  const quarters = x * 4;
  return Number.isInteger(quarters) && quarters % 2 !== 0 ? pyRoundInt(x * 10) / 10 : Number(x.toFixed(1));
}

export function pyRound2(x: number): number {
  const eighths = x * 8;
  if (Number.isInteger(eighths) && eighths % 2 !== 0) {
    const j = Math.floor(x * 100);
    return (j % 2 === 0 ? j : j + 1) / 100;
  }
  return Number(x.toFixed(2));
}

export function pyRoundInt(x: number): number {
  const f = Math.floor(x);
  const d = x - f;
  return d > 0.5 || (d === 0.5 && f % 2 !== 0) ? f + 1 : f;
}

export function floorDiv(a: number, b: number): number {
  const q = Math.floor(a / b);
  return q * b > a ? q - 1 : (q + 1) * b <= a ? q + 1 : q;
}

const byCodePoint = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);

const firstOf = <T>(xs: (T | null | undefined)[]): T | null => xs.find((x) => x != null) ?? null;

export function mergeRosterCounts(parts: RosterCountsResp[]): RosterCountsResp {
  const nows = parts.flatMap((p) => p.now ?? []);
  const watched = parts.filter((p) => p.watch);
  const watch: NonNullable<RosterCountsResp["watch"]> = {};
  for (const p of watched) {
    for (const [id, w] of Object.entries(p.watch!)) if (!(id in watch) || p.counts?.[id]) watch[id] = w;
  }
  return {
    counts: Object.assign({}, ...parts.map((p) => p.counts ?? {})),
    ...(nows.length ? { now: Math.max(...nows) } : {}),
    ...(watched.length ? { watch } : {}),
  };
}

export function newestLiveRev(parts: LiveRev[]): LiveRev {
  return parts.reduce<LiveRev | null>((best, p) =>
    !best || (p.live_fetched_at ?? -Infinity) > (best.live_fetched_at ?? -Infinity) ? p : best, null) ?? { live_rev: null };
}

export function mergeRecent(parts: UnattributedRecentResp[], limit: number): UnattributedRecentResp {
  const at = (s: string | null) => s ?? "";
  return { messages: parts.flatMap((p) => p.messages ?? []).sort((a, b) => byCodePoint(at(b.created_at), at(a.created_at))).slice(0, limit) };
}

export function mergeSalesAttr(parts: SalesNeedingAttributionResp[], limit: number): SalesNeedingAttributionResp {
  const at = (s: string | null) => s ?? "";
  return { rows: parts.flatMap((p) => p.rows ?? []).sort((a, b) => byCodePoint(at(b.occurred_at), at(a.occurred_at))).slice(0, limit) };
}

export function mergeCoverage(parts: CoverageResp[]): CoverageResp {
  if (!parts.length) throw new Error("Coverage unavailable: no Cell answered");
  const per_account = parts.flatMap((p) => p.per_account ?? []);
  const outbound = per_account.reduce((n, r) => n + r.outbound_total, 0);
  const attributed = per_account.reduce((n, r) => n + r.attributed_count, 0);
  return {
    from: parts[0]?.from ?? null, to: parts[0]?.to ?? null,
    automation_employee_present: parts.some((p) => p.automation_employee_present),
    per_account,
    totals: { outbound_total: outbound, coverage_pct: outbound > 0 ? pyRound1((attributed / outbound) * 100) : 0 },
  };
}

const TIER_RANK: Record<IngestTier, number> = { green: 0, yellow: 1, red: 2 };

export function mergeIngestHealth(parts: IngestHealthResp[]): IngestHealthResp {
  if (!parts.length) throw new Error("Ingest health unavailable: no Cell answered");
  const overall = parts.reduce<IngestTier>((w, p) => (TIER_RANK[p.overall_status] > TIER_RANK[w] ? p.overall_status : w), "green");
  const as_of = parts.reduce((latest, p) => p.as_of > latest ? p.as_of : latest, parts[0].as_of);
  return { overall_status: overall, as_of, accounts: parts.flatMap((p) => p.accounts ?? []) };
}

const HEALTH_RANK: Record<ProxyHealth["state"], number> = { healthy: 0, suspect: 1, rechecking: 2, bad: 3 };
const worse = (a: ProxyHealth | undefined, b: ProxyHealth | undefined) =>
  !a || (b && HEALTH_RANK[b.state] > HEALTH_RANK[a.state]) ? b : a;
const uniq = <T>(xs: T[], key: (x: T) => string = String) => [...new Map(xs.map((x) => [key(x), x])).values()];

interface PoolPart { size: number; account_ids: string[]; bad: number; proxies?: { slot: number; health?: ProxyHealth }[] }
interface ProxiesPart { proxies: (ProxyMeta & { cell?: string })[]; pool?: PoolPart; accounts?: { id: string; cell?: string }[] }

export function mergeProxies<T extends ProxiesPart>(parts: T[]): T {
  const out = { ...parts[0], proxies: parts.flatMap((p) => p.proxies) } as T;
  const pools = parts.flatMap((p) => p.pool ?? []);
  if (pools.length) {
    const slots = new Map<number, { slot: number; health?: ProxyHealth }>();
    for (const r of pools.flatMap((p) => p.proxies ?? [])) {
      const was = slots.get(r.slot);
      slots.set(r.slot, was ? { ...was, health: worse(was.health, r.health) } : r);
    }
    out.pool = {
      size: Math.max(...pools.map((p) => p.size)), bad: pools.every((p) => p.proxies) ? [...slots.values()].filter((p) => p.health?.state === "bad").length
        : Math.max(...pools.map((p) => p.bad)),
      account_ids: uniq(pools.flatMap((p) => p.account_ids ?? [])),
      ...(pools.some((p) => p.proxies) ? { proxies: [...slots.values()].sort((a, b) => a.slot - b.slot) } : {}),
    };
  }
  if (parts.some((p) => p.accounts)) out.accounts = uniq(parts.flatMap((p) => p.accounts ?? []), (a) => JSON.stringify([a.cell, a.id]));
  return out;
}

const CHAT_COUNTS = ["direct_messages_sent", "direct_ppvs_sent", "ppvs_unlocked", "character_count", "fans_chatted",
  "sales_cents", "ppv_sales_cents", "tip_sales_cents", "direct_message_sales_cents", "mass_message_sales_cents",
  "priority_mass_message_sales_cents", "fans_who_spent", "replies"] as const;

type RawChatRow = ChattingStatsRow & { chat_tip_cents?: number; reply_seconds?: number; usd_fans_chatted?: number };

const pct = (num: number, den: number) => (den ? pyRound2(num * 100 / den) : null);

export function mergeChattingStats(parts: ChattingStatsResp[]): ChattingStatsResp {
  const byEmployee = new Map<number, RawChatRow & { chat_tip_cents: number; reply_seconds: number; usd_fans_chatted: number }>();
  for (const r of parts.flatMap((p) => p.employees ?? []) as RawChatRow[]) {
    const was = byEmployee.get(r.employee_id);
    if (!was) {
      byEmployee.set(r.employee_id, { ...r, per_account: [...r.per_account], chat_tip_cents: r.chat_tip_cents ?? 0,
        reply_seconds: r.reply_seconds ?? 0, usd_fans_chatted: r.usd_fans_chatted ?? r.fans_chatted });
      continue;
    }
    was.display_name ??= r.display_name;
    Object.assign(was, subtotalsOf([was, r]));
    for (const k of CHAT_COUNTS) was[k] += r[k];
    was.chat_tip_cents += r.chat_tip_cents ?? 0;
    was.reply_seconds += r.reply_seconds ?? 0;
    was.usd_fans_chatted += r.usd_fans_chatted ?? r.fans_chatted;
    was.per_account.push(...r.per_account);
    if (r.clocked_minutes != null) was.clocked_minutes = Math.max(was.clocked_minutes ?? 0, r.clocked_minutes);
  }
  const employees = [...byEmployee.values()].map(({ chat_tip_cents: tips, reply_seconds: seconds, usd_fans_chatted, ...row }) => {
    const spent = row.direct_message_sales_cents + tips;
    const minutes = row.clocked_minutes;
    const mixed = otherSubtotalList(row.subtotals).length > 0;
    const hourly = (n: number) => (minutes ? pyRound2(n * 60 / minutes) : null);
    return {
      ...row,
      golden_ratio: pct(row.direct_ppvs_sent, row.direct_messages_sent),
      unlock_rate: pct(row.ppvs_unlocked, row.direct_ppvs_sent),
      fan_cvr: pct(row.fans_who_spent, usd_fans_chatted),
      avg_spend_per_fan_cents: row.fans_who_spent ? floorDiv(spent, row.fans_who_spent) : null,
      avg_reply_seconds: row.replies ? pyRoundInt(seconds / row.replies) : null,
      sales_per_clocked_hour_cents: minutes && !mixed ? floorDiv(spent * 60, minutes) : null,
      messages_per_clocked_hour: hourly(row.direct_messages_sent),
      fans_chatted_per_clocked_hour: hourly(row.fans_chatted),
    };
  }).sort((a, b) => b.sales_cents - a.sales_cents);
  return {
    employees,
    attribution_fallback: firstOf(parts.map((p) => p.attribution_fallback)),
    chatter_ids: firstOf(parts.map((p) => p.chatter_ids)),
    ...subtotalsOf(parts),
  };
}

const SERIES = ["sales_cents", "direct_messages_sent", "direct_ppvs_sent", "ppvs_unlocked", "fans_chatted"] as const;
const zeroFigures = (): ChattingSeriesFigures => ({
  sales_cents: 0, direct_messages_sent: 0, direct_ppvs_sent: 0, ppvs_unlocked: 0, fans_chatted: 0,
});
const addFigures = (to: ChattingSeriesFigures, from: ChattingSeriesFigures | undefined) => {
  for (const k of SERIES) to[k] += from?.[k] ?? 0;
};

export function mergeChattingSeries(parts: ChattingSeriesResp[], bucket: Gran): ChattingSeriesResp {
  const points = new Map<string, ChattingSeriesPoint>();
  const order = new Map<string, [string, number]>();
  const byEmployee = new Map<string, Map<string, ChattingSeriesFigures>>();
  for (const p of parts) {
    const seen = new Map<string, number>();
    const keys = (p.series ?? []).map((pt) => {
      const nth = seen.get(pt.start) ?? 0;
      seen.set(pt.start, nth + 1);
      const key = `${pt.start}#${nth}`;
      if (!points.has(key)) {
        points.set(key, { start: pt.start, ...zeroFigures() });
        order.set(key, [pt.start, nth]);
      }
      addFigures(points.get(key)!, pt);
      return key;
    });
    for (const [eid, figures] of Object.entries(p.by_employee ?? {})) {
      const own = byEmployee.get(eid) ?? new Map<string, ChattingSeriesFigures>();
      byEmployee.set(eid, own);
      figures.forEach((f, i) => {
        const key = keys[i];
        if (key === undefined) return;
        if (!own.has(key)) own.set(key, zeroFigures());
        addFigures(own.get(key)!, f);
      });
    }
  }
  const keys = [...order.keys()].sort((a, b) => {
    const [sa, na] = order.get(a)!;
    const [sb, nb] = order.get(b)!;
    return sa.localeCompare(sb) || na - nb;
  });
  const by_employee: Record<string, ChattingSeriesFigures[]> = {};
  for (const eid of [...byEmployee.keys()].sort((a, b) => Number(a) - Number(b))) {
    by_employee[eid] = keys.map((k) => byEmployee.get(eid)!.get(k) ?? zeroFigures());
  }
  return {
    bucket: parts[0]?.bucket ?? bucket,
    series: keys.map((k) => points.get(k)!),
    by_employee,
    attribution_fallback: firstOf(parts.map((p) => p.attribution_fallback)),
    ...subtotalsOf(parts),
  };
}

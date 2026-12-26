"use client";


import { PartialCells } from "@/components/ui/PartialCells";
import { UncountedSales } from "@/components/ui/UncountedSales";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";

import { usePrincipalId } from "@/hooks/useEmployeeKey";
import { appliedQuery, type AppliedSettings } from "@/lib/appliedSettings";
import { fmtCents, money, otherSubtotals } from "@/lib/format";
import { fanDeepLinkHref } from "@/lib/popoutRoute";
import { mergeReportRevenue, mergeTopFans, mergeTopTippers, type ReportRevResp } from "@/lib/cellReads";
import { mergePerModel, oneOrAcrossCellsPartial, type CellPartial } from "@/lib/cellStats";
import { relay } from "@/lib/relay";
import type { TopTippersResp } from "@/hooks/useTopTippers";
import type { PerModelResp, UncountedEntry } from "@/hooks/useStats";
import { CREATOR_POOL, settlePool } from "@/lib/settlePool";
import { uncountedIn } from "@/lib/uncounted";
import {
  METRIC_LABEL, metricPath, WINDOW_LABEL, windowRange,
  type ChatMarker, type DataMarker, type Marker,
} from "./markers";

type Counted = { cents?: number; uncounted?: (UncountedEntry | undefined)[] };
type Reading = CellPartial & ({ total: string; others?: string } & Counted | { rows: Array<{ name: string; value: string } & Counted>; more?: number });

interface FanReportResp { top_fans?: Array<{ fan_name?: string | null; username?: string | null; fan_id: number | string; total_cents?: number | null; currency: string }> }

const BG = { priority: "background" as const };
const fan = (name: string | null | undefined, user: string | null | undefined, id: number | string) =>
  name || (user ? `@${user}` : `Fan ${id}`);

const SHOWN = 5;

async function read(m: DataMarker, account: string | null, accounts: string[], tz: string | null): Promise<Reading> {
  if (m.metric === "unread") {
    const ids = account ? [account] : accounts;
    const got = await settlePool(ids, CREATOR_POOL, (id) =>
      relay.get<{ chatMessagesCount?: number | null }>("/api/of/v2/users/me", { accountId: id, ...BG }));
    const counts = got.map((r) => (r.status === "fulfilled" ? r.value?.chatMessagesCount : undefined));
    if (counts.some((c) => typeof c !== "number")) throw new Error("no unread count");
    return { total: (counts as number[]).reduce((a, b) => a + b, 0).toLocaleString("en-US") };
  }
  const range = windowRange(m.window, tz)!;
  const path = metricPath(m.metric, range, account);
  const scoped = (e: UncountedEntry | undefined) => uncountedIn(e, range[1]);
  switch (m.metric) {
    case "revenue": {
      const r = await oneOrAcrossCellsPartial<ReportRevResp>(path, account, mergeReportRevenue, BG);
      const own = r.currency ?? "USD";
      const sum = r.rows.reduce((a, x) => a + x.total_cents, 0);
      return { failedCells: r.failedCells, total: money(sum, own, fmtCents), others: otherSubtotals(r.subtotals, own),
        cents: sum, uncounted: Object.values(r.uncounted ?? {}).map(scoped) };
    }
    case "per_model": {
      const r = await oneOrAcrossCellsPartial<PerModelResp>(path, account, mergePerModel, BG);
      const all = r.per_model ?? [];
      return {
        failedCells: r.failedCells,
        rows: all.slice(0, SHOWN).map((x) => ({
          name: x.display_name || x.account_id, value: money(x.total_revenue_cents ?? 0, x.currency, fmtCents),
          cents: x.total_revenue_cents ?? 0, uncounted: [scoped(x.uncounted)],
        })),
        more: Math.max(0, all.length - SHOWN),
      };
    }
    case "top_spenders": {
      const r = await oneOrAcrossCellsPartial<FanReportResp>(path, account, mergeTopFans(5), BG);
      return { failedCells: r.failedCells, rows: (r.top_fans ?? []).slice(0, 5).map((x) => ({ name: fan(x.fan_name, x.username, x.fan_id), value: money(x.total_cents ?? 0, x.currency, fmtCents) })) };
    }
    case "top_tippers": {
      const r = await oneOrAcrossCellsPartial<TopTippersResp>(path, account, mergeTopTippers(5), BG);
      return { failedCells: r.failedCells, rows: r.rows.slice(0, 5).map((x) => ({ name: fan(x.fan?.display_name, x.fan?.username, x.fan_id), value: money(x.total_cents ?? 0, x.currency === undefined ? "USD" : x.currency, fmtCents) })) };
    }
  }
}

function Shown({ r, text, brief }: { r: Counted; text: string; brief?: boolean }) {
  return r.uncounted ? <UncountedSales entries={r.uncounted} cents={r.cents ?? 0} brief={brief}>{text}</UncountedSales> : <>{text}</>;
}

const statusOf = (e: unknown): number | undefined => (e as { status?: unknown } | null)?.status as number | undefined;

const CARD = "rounded-xl border border-border bg-bg px-3 py-2 text-[13px]";

function DataCard({ marker, account, accounts }: { marker: DataMarker; account: string | null; accounts: string[] | null }) {
  const applied = useQuery<AppliedSettings>(appliedQuery(usePrincipalId(), account));
  const tz = applied.data?.preferences?.report_tz ?? null;
  const allUnread = marker.metric === "unread" && !account;
  const q = useQuery({
    queryKey: ["assistant-card", marker.metric, marker.window, account, accounts, tz],
    queryFn: () => read(marker, account, accounts ?? [], tz),
    enabled: !applied.isPending && !(allUnread && !accounts?.length),
    staleTime: 60_000,
    retry: false,
  });
  const title = `${METRIC_LABEL[marker.metric]} · ${WINDOW_LABEL[marker.window]} · ${account ? "This model" : "All models"}`;
  let body;
  if (allUnread && accounts?.length === 0) body = <p className="text-fg-dim">No models connected</p>;
  else if (q.isError) body = <p className="text-fg-dim">{statusOf(q.error) === 403 ? "Not available for your role" : "Couldn't load this right now"}</p>;
  else if (!q.data) body = <p className="text-fg-dim animate-pulse">Loading…</p>;
  else if ("total" in q.data) body = <p className="text-[18px] font-semibold text-fg"><Shown r={q.data} text={q.data.total} />{q.data.others && ` · ${q.data.others}`}</p>;
  else if (q.data.rows.length === 0) body = <p className="text-fg-dim">Nothing in this window</p>;
  else body = (
    <>
      <ol className="flex flex-col gap-0.5">
        {q.data.rows.map((r, i) => (
          <li key={i} className="flex justify-between gap-3">
            <span className="truncate">{r.name}</span>
            <span className="font-medium text-fg tabular-nums"><Shown r={r} text={r.value} brief /></span>
          </li>
        ))}
      </ol>
      {!!q.data.more && <p className="text-[11px] text-fg-dim">Top {SHOWN} models · {q.data.more} more</p>}
    </>
  );
  return (
    <div className={CARD} data-testid="assistant-data-card">
      <p className="text-[11px] text-fg-dim">{title}</p>
      <PartialCells cells={q.data?.failedCells} className="text-[11px]" />
      {body}
    </div>
  );
}

function ChatButton({ marker, account, onNavigate }: { marker: ChatMarker; account: string | null; onNavigate?: () => void }) {
  const q = useQuery({
    queryKey: ["assistant-fan", account, marker.handle.toLowerCase()],
    queryFn: () => relay.get<{ id?: number | string | null }>(`/api/of/v2/users/${encodeURIComponent(marker.handle)}`, { accountId: account, ...BG }),
    enabled: !!account,
    staleTime: 5 * 60_000,
    retry: false,
  });
  const id = q.data?.id;
  if (!account || id == null || id === "") return null;
  return (
    <Link
      href={fanDeepLinkHref(account, id)}
      onClick={onNavigate}
      className="self-start rounded-full border border-border bg-bg px-3 py-1 text-[13px] font-medium text-accent hover:border-accent"
    >
      Open @{marker.handle}&apos;s chat
    </Link>
  );
}

export function MarkerCards({
  markers, focus, accountIds, canChat, onNavigate,
}: { markers: Marker[]; focus: string | null; accountIds: string[] | null; canChat: boolean; onNavigate?: () => void }) {
  return (
    <div className="flex flex-col gap-1.5">
      {markers.map((m, i) =>
        m.kind === "chat"
          ? canChat && <ChatButton key={i} marker={m} account={focus} onNavigate={onNavigate} />
          : <DataCard key={i} marker={m} account={m.scope === "this" ? focus : null} accounts={accountIds} />,
      )}
    </div>
  );
}

"use client";


import { useMemo, useState } from "react";
import Link from "next/link";
import { MessageSquare, StickyNote } from "lucide-react";

import { ExtraTag } from "@/components/ui/primitives";
import { PartialCells } from "@/components/ui/PartialCells";
import {
  EmptyState, IF_TABLE, IfButton, IfFilterFold, IfPager, IfRangePicker, IfSegmented, IfSelect, IfSwitch, InflowwPageHeader,
  countActiveFilters, type IfOption,
} from "@/components/ui/infloww";
import { AccountAvatarPicture } from "@/components/ui/AccountAvatarPicture";
import { NotWiredNote, useGreyTap } from "@/components/chat/NotWired";
import { errMsg } from "@/components/growth/_bits";
import { PIN_SHADOW } from "@/components/growth/LinksListFrame";
import {
  useAutoFollowRecords, useAutoFollowStats, useAutoFollowSwitch,
  type AutoFollowStatsRow, type RecordQuery, type RecordSort,
} from "@/hooks/useAutoFollowList";
import { useAccounts, useActiveAccounts } from "@/hooks/useAccounts";
import { type AccountMeta } from "@/lib/relay";
import { accountPresentation } from "@/lib/capabilityPresentation";
import { cn } from "@/lib/utils";
import { onPopoutClick } from "@/lib/popoutRoute";
import { fmtAgo, fmtCents } from "@/lib/format";
import { SkeletonRows } from "@/components/ui/Skeleton";
import { usePagedFilters } from "@/hooks/pagedFilters";
import { useAccountPlatform } from "@/hooks/useCan";
import { copyPlatformName } from "@/lib/platform";

const MONTHS = ["January", "February", "March", "April", "May", "June", "July",
  "August", "September", "October", "November", "December"];
const PAGE = 20;

function utc(iso: string): Date {
  return new Date(/[zZ]|[+-]\d\d:\d\d$/.test(iso) ? iso : `${iso}Z`);
}

const pad = (n: number) => String(n).padStart(2, "0");

export function formatFollowedAt(iso: string | null): string {
  if (!iso) return "-";
  const d = utc(iso);
  if (Number.isNaN(d.getTime())) return "-";
  const h = d.getHours() % 12 || 12;
  return `${MONTHS[d.getMonth()]} ${pad(d.getDate())}, ${d.getFullYear()} ${pad(h)}:${pad(d.getMinutes())} ${d.getHours() < 12 ? "AM" : "PM"}`;
}

function formatDate(iso: string | null): string {
  if (!iso) return "-";
  const d = utc(iso);
  return Number.isNaN(d.getTime()) ? "-" : `${MONTHS[d.getMonth()]} ${pad(d.getDate())}, ${d.getFullYear()}`;
}

const usd = fmtCents;

type OnFilter = "all" | "on" | "off";

const ON_FILTERS: IfOption<OnFilter>[] = [
  { value: "all", label: "All" },
  { value: "on", label: "On" },
  { value: "off", label: "Off" },
];
const NO_FILTERS: { creator: string; onFilter: OnFilter } = { creator: "all", onFilter: "all" };
const RESET = "border-accent text-accent";
const W = { total: "max-md:whitespace-normal max-md:leading-tight md:w-[120px]", last: "w-[200px]", action: "w-[80px]" };

export const followBackNote = (platform: string) =>
  `To also follow fans who just subscribed, turn on "Auto follow back my fans" in ${platform} ` +
  "(Settings → Fans and following). Counts here are only the fans Auto-follow followed.";

export default function AutoFollowList({ accounts, accountsLoading = false }: {
  accounts: AccountMeta[];
  accountsLoading?: boolean;
}) {
  const stats = useAutoFollowStats();
  const loading = accountsLoading || stats.isLoading;
  const sw = useAutoFollowSwitch();
  const [creator, setCreator] = useState<string>("all");
  const [onFilter, setOnFilter] = useState<OnFilter>("all");
  const platform = copyPlatformName(useAccountPlatform(creator === "all" ? null : creator));
  const [details, setDetails] = useState<string | null>(null);

  const byId = useMemo(() => {
    const m = new Map<string, AutoFollowStatsRow>();
    for (const r of stats.data?.rows ?? []) m.set(r.account_id, r);
    return m;
  }, [stats.data]);

  const partial = !!stats.data?.failedCells?.length;
  const rows = accounts
    .map((a) => ({ account: a, s: byId.get(a.id) ?? null }))
    .filter(({ account }) => creator === "all" || account.id === creator)
    .filter(({ s }) => onFilter === "all" || (s != null ? (onFilter === "on") === !!s.on : !partial && onFilter === "off"));

  const creators: IfOption[] = [
    { value: "all", label: "Search Creator name" },
    ...accounts.map((a) => ({ value: a.id, label: a.nickname || a.id })),
  ];

  const detailsAccount = accounts.find((a) => a.id === details) ?? null;
  if (detailsAccount) {
    return <AutoFollowDetails account={detailsAccount} stats={byId.get(detailsAccount.id) ?? null} onBack={() => setDetails(null)} />;
  }

  return (
    <div className="space-y-4 p-4 md:pb-24">
      <p className="hidden text-[14px] text-fg-dim md:block">Automatically follow fans whose subscriptions have expired</p>
      <div className="flex flex-wrap items-center gap-1 rounded-lg bg-[#b8981a15] px-3 py-2 text-[12px] text-[#b8991a]">
        <StickyNote aria-hidden className="h-4 w-4 shrink-0" />
        <span>
          {followBackNote(platform)}
        </span>
        <ExtraTag />
        <a href="https://help.infloww.com/en/articles/262109-auto-follow" target="_blank" rel="noreferrer"
          className="text-accent hover:underline">Learn more about settings</a>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="flex flex-wrap items-center gap-6">
          <IfFilterFold active={countActiveFilters({ creator, onFilter }, NO_FILTERS, ["creator", "onFilter"])}>
            <label className="flex items-center gap-1 text-[14px] text-fg">
              <span>Creator:</span>
              <IfSelect aria-label="Creator" searchable value={creator} options={creators} onChange={setCreator}
                className="w-[212px]" />
            </label>
            <label className="flex items-center gap-1 text-[14px] text-fg">
              <span>Auto-follow:</span>
              <IfSelect aria-label="Auto-follow" value={onFilter} options={ON_FILTERS} onChange={setOnFilter}
                className="w-[212px]" />
            </label>
          </IfFilterFold>
        </div>
        <IfButton className={RESET} onClick={() => { setCreator("all"); setOnFilter("all"); }}>Reset</IfButton>
      </div>
      {stats.isError && <div className="text-sm text-err">{errMsg(stats.error, "Could not load Auto-follow stats")}</div>}
      <PartialCells cells={stats.data?.failedCells} className="text-xs" />
      {sw.isError && <div className="text-sm text-err">{errMsg(sw.error, "Could not switch Auto-follow")}</div>}
      <div className="max-h-[calc(100dvh-280px)] overflow-auto">
        <table className={cn(IF_TABLE.table, "md:min-w-[880px]")}>
          <thead className="sticky top-0 z-10">
            <tr>
              <th className={cn(IF_TABLE.th, IF_TABLE.thDivider)}>Creator name</th>
              <th className={cn(IF_TABLE.th, IF_TABLE.thDivider, W.total)}>Total follows</th>
              <th className={cn(IF_TABLE.th, IF_TABLE.thDivider)}>Today</th>
              <th className={cn(IF_TABLE.th, IF_TABLE.thDivider)}>Yesterday</th>
              <th className={cn(IF_TABLE.th, IF_TABLE.thDivider)}>7 days</th>
              <th className={cn(IF_TABLE.th, IF_TABLE.thDivider)}>30 days</th>
              <th className={cn(IF_TABLE.th, IF_TABLE.thDivider, W.last)}>Last followed</th>
              <th className={cn(IF_TABLE.th, PIN_SHADOW, "sticky right-0 z-20", W.action)}>Action</th>
            </tr>
          </thead>
          <tbody>
            {loading && <SkeletonRows cols={8} rows={4} cellClassName={IF_TABLE.td} />}
            {!loading && rows.length === 0 && (
              <tr><td colSpan={8}><EmptyState className="min-h-[400px]" /></td></tr>
            )}
            {rows.map(({ account, s }) => {
              const missing = partial && !s;
              const on = !!s?.on;
              const label = account.nickname || account.id;
              const follow = accountPresentation(account, "follow");
              const gap = follow.mode === "show" ? null : follow.reason;
              return (
                <tr key={account.id} data-testid={`af-row-${account.id}`} title={gap ?? undefined}
                  aria-disabled={gap && !on ? true : undefined}
                  className={cn(IF_TABLE.row, gap ? "cursor-not-allowed text-fg-dim" : "cursor-pointer hover:bg-bg-elev-2")}
                  onClick={gap ? undefined : () => setDetails(account.id)}>
                  <td className={IF_TABLE.td}>
                    <span className="flex items-center gap-2">
                      <span className="relative block size-8 shrink-0 overflow-hidden rounded-full">
                        <AccountAvatarPicture account={account} letters={1} initialClassName="text-xs" />
                      </span>
                      {label}
                    </span>
                  </td>
                  <td className={IF_TABLE.td}>{missing ? "—" : (s?.total ?? 0)}</td>
                  <td className={IF_TABLE.td}>{missing ? "—" : (s?.today ?? 0)}</td>
                  <td className={IF_TABLE.td}>{missing ? "—" : (s?.yesterday ?? 0)}</td>
                  <td className={IF_TABLE.td}>{missing ? "—" : (s?.d7 ?? 0)}</td>
                  <td className={IF_TABLE.td}>{missing ? "—" : (s?.d30 ?? 0)}</td>
                  <td className={cn(IF_TABLE.td, "whitespace-nowrap")}>
                    <LastFollowed iso={s?.last_followed_at ?? null} />
                  </td>
                  <td className={cn(IF_TABLE.td, PIN_SHADOW, "sticky right-0 bg-bg")} onClick={(e) => e.stopPropagation()}>
                    <RowSwitch label={label} on={on} offReason={gap && !on ? gap : undefined}
                      disabled={sw.isPending || stats.isLoading || missing}
                      onChange={(enable) => sw.mutate({ accountId: account.id, enable })} />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function RowSwitch({ label, on, offReason, disabled, onChange }: {
  label: string;
  on: boolean;
  offReason?: string;
  disabled: boolean;
  onChange: (enable: boolean) => void;
}) {
  const tap = useGreyTap(offReason);
  return (
    <span className="relative inline-flex">
      <IfSwitch aria-label={`Auto-follow ${label}`} checked={on} disabled={disabled} grey={tap.props} onChange={onChange} />
      <NotWiredNote open={tap.open} className="right-full top-1/2 mr-2 -translate-y-1/2">{offReason}</NotWiredNote>
    </span>
  );
}

function LastFollowed({ iso }: { iso: string | null }) {
  const at = iso ? utc(iso) : null;
  const ago = at && !Number.isNaN(at.getTime()) ? fmtAgo(at.toISOString()) : null;
  if (!ago) return <>-</>;
  return <span title={formatFollowedAt(iso)}>{ago}</span>;
}

const SORTS: Array<{ key: RecordSort; label: string }> = [
  { key: "followed_at", label: "Follow date" },
  { key: "spend", label: "Total spend" },
  { key: "expiry", label: "Expiry date" },
];

function localMidnight(day: string, plusDays = 0): string | null {
  if (!day) return null;
  const [y, m, d] = day.split("-").map(Number);
  return new Date(y, m - 1, d + plusDays).toISOString();
}

function localDay(offsetDays = 0): string {
  const d = new Date();
  d.setDate(d.getDate() + offsetDays);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

type HistoryPeriod = "total" | "today" | "yesterday" | "7d" | "30d" | "custom";

const PERIOD_OPTIONS: IfOption<Exclude<HistoryPeriod, "custom">>[] = [
  { value: "total", label: "Total" },
  { value: "today", label: "Today" },
  { value: "yesterday", label: "Yesterday" },
  { value: "7d", label: "7 days" },
  { value: "30d", label: "30 days" },
];

function periodRange(p: Exclude<HistoryPeriod, "custom">): { from: string; to: string } {
  if (p === "total") return { from: "", to: "" };
  const today = localDay(0);
  if (p === "today") return { from: today, to: today };
  if (p === "yesterday") { const y = localDay(-1); return { from: y, to: y }; }
  if (p === "7d") return { from: localDay(-6), to: today };
  return { from: localDay(-29), to: today };
}

function activePeriod(from: string, to: string): HistoryPeriod {
  for (const o of PERIOD_OPTIONS) {
    const r = periodRange(o.value);
    if (r.from === from && r.to === to) return o.value;
  }
  return "custom";
}

export function AutoFollowDetails({ account, stats, onBack }: {
  account: AccountMeta;
  stats?: AutoFollowStatsRow | null;
  onBack: () => void;
}) {
  const { sort, order, from, to, page, set, setPage } = usePagedFilters<{
    sort: RecordSort; order: RecordQuery["order"]; from: string; to: string;
  }>({ sort: "followed_at", order: "desc", from: "", to: "" });
  const q = useAutoFollowRecords(account.id, {
    sort, order, start: localMidnight(from), end: localMidnight(to, 1),
    limit: PAGE, offset: (page - 1) * PAGE,
  });
  const total = q.data?.total ?? 0;
  const period = activePeriod(from, to);

  const sortBy = (key: RecordSort) =>
    set(key === sort ? { order: order === "desc" ? "asc" : "desc" } : { sort: key, order: "desc" });

  return (
    <div className="space-y-4 p-4">
      <nav aria-label="Breadcrumb" className="flex items-center gap-2 text-[14px]">
        <button type="button" className="text-fg-dim hover:text-accent" onClick={onBack}>Auto-Follow</button>
        <span className="text-fg-dim">/</span>
        <span className="font-medium text-fg">Details</span>
      </nav>
      <div className="flex flex-wrap items-center justify-between gap-4 rounded-lg border border-border bg-bg-elev-1 px-4 py-3">
        <div className="flex items-center gap-3">
          <span className="relative block size-10 shrink-0 overflow-hidden rounded-full">
            <AccountAvatarPicture account={account} letters={1} initialClassName="text-sm" />
          </span>
          <div>
            <div className="text-[16px] font-medium text-fg">{account.nickname || account.id}</div>
            <div className="text-[12px] text-fg-dim">
              Last auto-follow: {formatFollowedAt(stats?.last_followed_at ?? null)}
            </div>
          </div>
        </div>
        <dl className="flex flex-wrap gap-8">
          {([["Total", stats?.total], ["Today", stats?.today], ["Yesterday", stats?.yesterday], ["7 days", stats?.d7], ["30 days", stats?.d30]] as const).map(([k, v]) => (
            <div key={k}>
              <dt className="text-[12px] text-fg-dim">{k}</dt>
              <dd className="mt-0.5 text-[18px] font-medium tabular-nums text-fg">{v ?? 0}</dd>
            </div>
          ))}
        </dl>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <span className="text-[14px] font-medium text-fg">Follow history</span>
          <IfSegmented
            aria-label="Follow history period"
            options={PERIOD_OPTIONS}
            value={period as Exclude<HistoryPeriod, "custom">}
            onChange={(p) => set(periodRange(p))}
            compact
          />
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <IfRangePicker from={from} to={to} onChange={(r) => set({ from: r.from, to: r.to })} />
          <IfButton className={RESET} onClick={() => set({ from: "", to: "" })}>Reset</IfButton>
        </div>
      </div>
      {q.isError && <div className="text-sm text-err">{errMsg(q.error, "Could not load the fans followed")}</div>}
      <div className="overflow-x-auto">
        <table className={cn(IF_TABLE.table, "min-w-[720px]")}>
          <thead>
            <tr>
              <th className={cn(IF_TABLE.th, IF_TABLE.thDivider)}>Fans name</th>
              {(["spend", "expiry", "followed_at"] as RecordSort[]).map((k) => {
                const label = SORTS.find((s) => s.key === k)!.label;
                return (
                  <th key={k} className={cn(IF_TABLE.th, IF_TABLE.thDivider)}
                    aria-sort={sort === k ? (order === "desc" ? "descending" : "ascending") : "none"}>
                    <button type="button" onClick={() => sortBy(k)} className={cn("hover:text-fg", sort === k && "text-fg")}>
                      {label}{sort === k ? (order === "desc" ? " ↓" : " ↑") : ""}
                    </button>
                  </th>
                );
              })}
              <th className={cn(IF_TABLE.th, W.action)}>Actions</th>
            </tr>
          </thead>
          <tbody>
            {q.isLoading && <SkeletonRows cols={5} rows={4} cellClassName={IF_TABLE.td} />}
            {!q.isLoading && (q.data?.rows.length ?? 0) === 0 && (
              <tr><td colSpan={5}><EmptyState className="min-h-[400px]" /></td></tr>
            )}
            {(q.data?.rows ?? []).map((r) => (
              <tr key={r.fan_id} className={IF_TABLE.row}>
                <td className={IF_TABLE.td}>
                  {r.name || r.username || r.fan_id}
                  {r.username && r.name && r.name !== r.username && (
                    <span className="text-fg-dim"> @{r.username}</span>
                  )}
                </td>
                <td className={IF_TABLE.td}>{usd(r.total_spend_cents)}</td>
                <td className={IF_TABLE.td}>{formatDate(r.expires_at)}</td>
                <td className={cn(IF_TABLE.td, "whitespace-nowrap")}>{formatFollowedAt(r.followed_at)}</td>
                <td className={IF_TABLE.td}>
                  <Link
                    aria-label="Chat"
                    title={`Chat with ${r.name || r.fan_id}`}
                    href={`/messages-pro/${encodeURIComponent(account.id)}/${r.fan_id}`}
                    onClick={(e) => onPopoutClick(e, `/messages-pro/${encodeURIComponent(account.id)}/${r.fan_id}`)}
                    className="inline-flex h-7 w-7 items-center justify-center rounded text-accent hover:bg-bg-elev-2 hover:text-accent-hover"
                  >
                    <MessageSquare className="h-4 w-4" aria-hidden />
                  </Link>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <span className="text-[13px] text-fg-dim">Followed: {total} {total === 1 ? "fan" : "fans"}</span>
        {total > PAGE && <IfPager total={total} noun={total === 1 ? "record" : "records"} page={page} size={PAGE} onPage={setPage} />}
      </div>
    </div>
  );
}

export function AutoFollowPage() {
  return (
    <div className="flex min-h-full flex-col">
      <InflowwPageHeader title="Auto-Follow" />
      <AutoFollowList accounts={useActiveAccounts()} accountsLoading={useAccounts().isLoading} />
    </div>
  );
}

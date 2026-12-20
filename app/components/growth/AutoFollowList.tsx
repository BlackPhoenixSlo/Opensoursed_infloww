"use client";


import { useMemo, useReducer, useState } from "react";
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
  INITIAL_DETAILS_STATE, autoFollowDetailsReducer, buildRecordQuery, type AutoFollowPeriodChoice,
} from "@/components/growth/autoFollowDetailsState";
import {
  useAutoFollowRecords, useAutoFollowStats, useAutoFollowSwitch,
  type AutoFollowStatsRow, type RecordSort,
} from "@/hooks/useAutoFollowList";
import { useAccounts, useActiveAccounts } from "@/hooks/useAccounts";
import { type AccountMeta } from "@/lib/relay";
import { accountPresentation } from "@/lib/capabilityPresentation";
import { cn } from "@/lib/utils";
import { onPopoutClick } from "@/lib/popoutRoute";
import { fmtAgo, fmtCents } from "@/lib/format";
import { SkeletonRows } from "@/components/ui/Skeleton";
import { useAccountPlatform } from "@/hooks/useCan";
import { copyPlatformName } from "@/lib/platform";
import { browserTimeZone } from "@/lib/shiftsClock";
import { todayISO } from "@/lib/dateRange";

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
              <IfSelect aria-label="Creator" searchable placeholder="Search Creator name"
                searchPlaceholder="Search Creator name" value={creator === "all" ? null : creator}
                options={creators} onChange={setCreator} className="w-[188px]" />
            </label>
            <label className="flex items-center gap-1 text-[14px] text-fg">
              <span>Auto-follow:</span>
              <IfSelect aria-label="Auto-follow" value={onFilter} options={ON_FILTERS} onChange={setOnFilter}
                className="w-[188px]" />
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

const PERIOD_OPTIONS: IfOption<AutoFollowPeriodChoice>[] = [
  { value: "total", label: "Total" },
  { value: "today", label: "Today" },
  { value: "yesterday", label: "Yesterday" },
  { value: "7d", label: "7 days" },
  { value: "30d", label: "30 days" },
];

export function AutoFollowDetails({ account, stats, onBack }: {
  account: AccountMeta;
  stats?: AutoFollowStatsRow | null;
  onBack: () => void;
}) {
  const [state, dispatch] = useReducer(autoFollowDetailsReducer, INITIAL_DETAILS_STATE);
  const tz = browserTimeZone();
  const query = useMemo(() => buildRecordQuery(state, tz, PAGE), [state, tz]);
  const q = useAutoFollowRecords(account.id, query);
  const total = q.data?.total ?? 0;
  const lastAutoFollowAt = stats !== undefined ? (stats?.last_followed_at ?? null) : (q.data?.rows[0]?.followed_at ?? null);
  const { sort, order, from, to, page, period } = state;

  const sortBy = (key: RecordSort) => dispatch({ type: "sort", key });

  return (
    <div className="space-y-4 p-4">
      <nav aria-label="Breadcrumb" className="flex items-center gap-2 text-[14px]">
        <button type="button" className="text-fg-dim hover:text-accent" onClick={onBack}>Auto-Follow</button>
        <span className="text-fg-dim">/</span>
        <span className="font-medium text-accent">Details</span>
      </nav>
      <div className="flex flex-wrap items-center justify-between gap-4 rounded-lg border border-border bg-bg-elev-1 px-5 py-4">
        <div className="flex items-center gap-3">
          <span className="relative block size-10 shrink-0 overflow-hidden rounded-full">
            <AccountAvatarPicture account={account} letters={1} initialClassName="text-sm" />
          </span>
          <span className="text-[20px] font-semibold text-fg">{account.nickname || account.id}</span>
        </div>
        <div className="text-[14px]">
          <span className="text-fg-dim">Last auto-follow: </span>
          <span className="font-medium text-fg">{formatFollowedAt(lastAutoFollowAt)}</span>
        </div>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-4">
        <h2 className="text-[15px] font-semibold text-fg">Follow history</h2>
        <div className="flex flex-wrap items-center gap-3">
          <IfSegmented
            aria-label="Follow history period"
            options={PERIOD_OPTIONS}
            value={period}
            onChange={(p) => {
              if (p !== "custom") dispatch({ type: "period", period: p, today: todayISO(tz) });
            }}
          />
          <IfRangePicker from={from} to={to} onChange={(r) => dispatch({ type: "range", from: r.from, to: r.to })} />
          <IfButton className={RESET} onClick={() => dispatch({ type: "reset" })}>Reset</IfButton>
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
                  <Link aria-label={`Chat with ${r.name || r.fan_id}`}
                    title="Chat"
                    href={`/messages-pro/${encodeURIComponent(account.id)}/${r.fan_id}`}
                    onClick={(e) => onPopoutClick(e, `/messages-pro/${encodeURIComponent(account.id)}/${r.fan_id}`)}
                    className="inline-flex h-8 w-8 items-center justify-center rounded text-fg-dim hover:bg-bg-elev-2 hover:text-accent">
                    <MessageSquare className="h-4 w-4" aria-hidden />
                  </Link>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-4 text-[14px] text-fg-dim">
        <span>Followed: {total} fans</span>
        {total > PAGE && (
          <IfPager total={total} noun="fans" page={page} size={PAGE} onPage={(p) => dispatch({ type: "page", page: p })} />
        )}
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

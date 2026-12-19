"use client";


import { ArrowLeft, Info, Search, Upload } from "lucide-react";

import { ExtraTag } from "@/components/ui/primitives";
import { HbButton, HbFilterLg } from "@/components/ui/infloww";
import {
  ACT, LEAD, Pager, STICKY_TD, TD, TH, TipHead, dateOnly, downloadCsv, useReportTz, DEFAULT_PAGE_SIZE, type PageSize,
} from "@/components/growth/LinksListFrame";
import { fmtCents, money } from "@/lib/format";
import { coverageText } from "@/components/growth/linkMetrics";
import { usePagedFilters } from "@/hooks/pagedFilters";
import { useOfTrackingFans, useOfTrackingLifetime, type OfTrackingFan, type OfTrackingLink } from "@/hooks/useGrowth";
import { useActionAllowed } from "@/components/shell/useGrantedPages";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";
import { cn } from "@/lib/utils";
import { SkeletonRows } from "@/components/ui/Skeleton";

const FAN_COLS: Array<{ title: string; key: "total" | "subs" | "posts" | "messages" | "streams" | "tips" | "other" }> = [
  { title: "Total", key: "total" },
  { title: "Subs", key: "subs" },
  { title: "Posts", key: "posts" },
  { title: "Messages", key: "messages" },
  { title: "Streams", key: "streams" },
  { title: "Tips", key: "tips" },
  { title: "Other", key: "other" },
];

export const LIFETIME_TIP = "All-time spend on OnlyFans after OF's cut (net), all sources";
const NAME_W = "w-[136px] sm:w-[240px]";
const NUM_W = "w-[104px] sm:w-[120px]";

function fanCents(f: OfTrackingFan, key: (typeof FAN_COLS)[number]["key"], net: boolean): number | null {
  return f[`${key}${net ? "_net" : ""}_cents` as keyof OfTrackingFan] as number | null;
}

export function LinkDetails({ accountId, link, net, onBack }: {
  accountId: string | null; link: OfTrackingLink; net: boolean; onBack: () => void;
}) {
  const q = useOfTrackingFans(accountId, link.id);
  const { reportTz } = useReportTz();
  const exportAllowed = useActionAllowed("export");
  const { search, page, pageSize, set, setPage } = usePagedFilters<{ search: string; pageSize: PageSize }>(
    { search: "", pageSize: DEFAULT_PAGE_SIZE },
  );

  const fans = q.data?.fans ?? [];
  const pending = q.data?.pending ?? 0;
  const cur = q.data?.currency === undefined ? "USD" : q.data.currency;
  const preLedger = !!q.data?.pre_ledger;
  const cols = FAN_COLS.filter((c) => c.key !== "other" || fans.some((f) => (f.other_cents ?? 0) !== 0));
  const needle = search.trim().toLowerCase();
  const matched = fans.filter((f) => !needle
    || f.name.toLowerCase().includes(needle) || f.username.toLowerCase().includes(needle));
  const pages = Math.max(1, Math.ceil(matched.length / pageSize));
  const current = Math.min(page, pages);
  const shown = matched.slice((current - 1) * pageSize, current * pageSize);
  const span = cols.length + 2;
  const lq = useOfTrackingLifetime(accountId, link.id, shown.map((f) => f.fan_id));
  const lifetime = (f: OfTrackingFan): number | null => lq.data?.fans?.[String(f.fan_id)]?.lifetime_net_cents ?? null;
  const ledgerLine = coverageText(
    { since: q.data?.coverage?.since ?? q.data?.counted_from ?? null, incomplete: !!q.data?.coverage?.incomplete },
    (d) => dateOnly(d, reportTz), "Spend from our ledger",
  ) ?? "Spend from our ledger";
  const [first, ...rest] = cols;
  const moneyOrDash = (c: number | null) => (c == null ? "—" : money(c, cur, fmtCents));
  const fanCell = (f: OfTrackingFan, c: (typeof cols)[number]) => (
    <td key={c.key} className={cn(TD, "tabular-nums")}>{moneyOrDash(fanCents(f, c.key, net))}</td>
  );
  const totalCell = (c: (typeof cols)[number]) => (
    <td key={c.key} className={cn(TD, "tabular-nums")}>
      {moneyOrDash(preLedger ? null : matched.reduce((t, f) => t + (fanCents(f, c.key, net) ?? 0), 0))}
    </td>
  );

  return (
    <section aria-label="Details" className="px-4 pt-4 mb-4 space-y-4">
      <div className="flex flex-wrap items-center gap-4">
        <button type="button" onClick={onBack} className={cn(ACT, "gap-1 flex")}>
          <ArrowLeft size={14} aria-hidden /> Tracking links
        </button>
        <h2 className="text-base font-semibold">Details</h2>
        <span className="text-base text-fg-dim truncate">{link.name}</span>
      </div>
      <div className="flex flex-wrap items-center gap-4">
        <span className="relative inline-flex w-[280px] max-w-full">
          <Search size={20} aria-hidden className={LEAD} />
          <input
            className={cn(HbFilterLg, "w-full pl-10")}
            aria-label="Search fan name"
            placeholder="Search fan name"
            value={search}
            onChange={(e) => set({ search: e.target.value })}
          />
        </span>
        {exportAllowed && (
          <HbButton variant="secondary" icon={Upload} disabled={matched.length === 0} title={`${EXTRA_LABEL}: downloads a CSV`}
            onClick={() => downloadCsv(`tracking-link-fans-${link.id}`, [
              ["Fan", "Username", ...cols.map((c) => c.title), "Currency"],
              ...matched.map((f) => [f.name, f.username, ...cols.map((c) => {
                const v = fanCents(f, c.key, net);
                return v == null ? "" : (v / 100).toFixed(2);
              }), cur ?? ""]),
            ], reportTz)}>
            Export fans
          </HbButton>
        )}
        <span className="flex items-center gap-2 text-sm text-fg-dim">
          <Info size={16} aria-hidden className="shrink-0" />
          {ledgerLine}
          ; a fan who came through several links is split between them by time.
          <ExtraTag />
        </span>
      </div>
      {q.isError && <div className="text-sm text-err">Unable to load page. Try again later</div>}
      {pending > 0 && fans.length > 0 && (
        <div className="text-sm text-fg-dim">Still counting {pending} {pending === 1 ? "link" : "links"}; figures may shift.</div>
      )}
      <div className="overflow-x-auto">
        <table aria-label="Link fans" className="w-full border-collapse table-fixed">
          <thead>
            <tr>
              <th className={cn(TH, NAME_W, "md:sticky md:left-0 md:z-10")}>Fan</th>
              {first && <th className={cn(TH, NUM_W)}>{first.title}</th>}
              <th className={cn(TH, NUM_W)}><TipHead title="Lifetime" tip={LIFETIME_TIP} /></th>
              {rest.map((c) => <th key={c.key} className={cn(TH, NUM_W)}>{c.title}</th>)}
            </tr>
          </thead>
          <tbody>
            {q.isLoading ? (
              <SkeletonRows cols={span} rows={5} cellClassName={TD} />
            ) : q.data?.counting && fans.length === 0 ? (
              <tr><td colSpan={span} className={cn(TD, "text-center text-fg-dim")}>
                Counting fans from OnlyFans… {pending} {pending === 1 ? "link" : "links"} left
              </td></tr>
            ) : shown.length === 0 ? (
              <tr><td colSpan={span} className={cn(TD, "text-center text-fg-dim")}>No data</td></tr>
            ) : (
              <>
                {shown.map((f) => (
                  <tr key={f.fan_id}>
                    <td className={cn(TD, STICKY_TD, "md:sticky md:left-0 md:z-[1]")}>
                      <div className="flex flex-col">
                        <span className="truncate text-sm">{f.name || f.username || f.fan_id}</span>
                        <span className="truncate text-[11px] text-fg-dim">
                          @{f.username || f.fan_id}
                          {f.also_claimed_by.length > 0 && " · also came through another link"}
                        </span>
                      </div>
                    </td>
                    {first && fanCell(f, first)}
                    <td className={cn(TD, "tabular-nums")}>{moneyOrDash(lifetime(f))}</td>
                    {rest.map((c) => fanCell(f, c))}
                  </tr>
                ))}
                <tr className="font-medium">
                  <td className={cn(TD, STICKY_TD, "md:sticky md:left-0 md:z-[1]")}>{needle ? "Total (filtered):" : "Total:"}</td>
                  {first && totalCell(first)}
                  <td className={TD} />
                  {rest.map(totalCell)}
                </tr>
              </>
            )}
          </tbody>
        </table>
      </div>
      {shown.length > 0 && (
        <Pager
          page={current}
          total={matched.length}
          size={pageSize}
          onPage={setPage}
          onSize={(s) => set({ pageSize: s })}
        />
      )}
    </section>
  );
}

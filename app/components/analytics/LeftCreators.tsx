"use client";

import { useCallback, useReducer } from "react";
import { useQuery } from "@tanstack/react-query";
import { ChevronDown, ChevronRight, Download } from "lucide-react";

import { IF_TABLE, IfButton, IfCard } from "@/components/ui/infloww";
import { useOptionalChatter } from "@/contexts/ChatterContext";
import { useOptionalUser } from "@/contexts/UserContext";
import { usePrincipalId } from "@/hooks/useEmployeeKey";
import { useLeftCreatorSalesEnabled } from "@/lib/appliedSettings";
import { fmtMoney, fmtPrice } from "@/lib/format";
import { relay, relayFile } from "@/lib/relay";
import { saveBlob } from "@/lib/saveFile";
import { cn } from "@/lib/utils";
import {
  INITIAL_LEFT_CREATORS_STATE,
  archiveKey,
  canDownload,
  creatorDisplayName,
  creatorTotals,
  isForbiddenError,
  leftCreatorsReducer,
  type LeftCreatorArchive,
  type LeftCreatorSalesResponse,
} from "./leftCreatorsState";

const ROUTE = "/admin/left-creators/sales";

function formatLeftDate(iso: string): string {
  return iso.length >= 10 ? iso.slice(0, 10) : iso;
}

function fmtNative(cents: number | null | undefined, currency: string | null | undefined): string {
  if (cents == null) return "—";
  if (currency) return fmtMoney(cents, currency);
  const abs = Math.abs(cents / 100).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return `${cents < 0 ? "-" : ""}${abs} (unknown currency)`;
}

function fmtNetNative(
  cents: number | null | undefined,
  sales: number,
  missingCount: number | null | undefined,
  currency: string | null | undefined,
): string {
  if (missingCount == null) {
    if (sales > 0 && cents === 0) return `${fmtNative(cents, currency)} (net unknown)`;
    return fmtNative(cents, currency);
  }
  if (sales > 0 && missingCount >= sales) return "—";
  const base = fmtNative(cents, currency);
  return missingCount > 0 ? `${base} (${missingCount} missing)` : base;
}

export default function LeftCreators() {
  const userCtx = useOptionalUser();
  const chatterCtx = useOptionalChatter();
  const principalId = usePrincipalId();
  const isChatter = Boolean(chatterCtx?.chatter && !userCtx?.user);
  const salesArchiveEnabled = useLeftCreatorSalesEnabled();

  const [state, dispatch] = useReducer(leftCreatorsReducer, INITIAL_LEFT_CREATORS_STATE);

  const query = useQuery<LeftCreatorSalesResponse>({
    queryKey: ["left-creators", "sales", principalId],
    queryFn: ({ signal }) => relay.get<LeftCreatorSalesResponse>(ROUTE, undefined, signal),
    enabled: !isChatter && salesArchiveEnabled,
    retry: (failureCount, err) => !isForbiddenError(err) && failureCount < 2,
  });

  const handleDownload = useCallback(async (creator: LeftCreatorArchive) => {
    const key = archiveKey(creator);
    if (!canDownload(state, key)) return;
    dispatch({ type: "downloadStart", key });
    try {
      const qs = new URLSearchParams({ left_at: creator.left_at }).toString();
      const { blob, name } = await relayFile(
        `/admin/left-creators/${encodeURIComponent(creator.account_id)}/sales.csv?${qs}`,
      );
      const fallback = `left-creator-${creator.account_id}-sales.csv`;
      await saveBlob(name ?? fallback, blob);
      dispatch({ type: "downloadDone", key });
    } catch (err) {
      const message = err instanceof Error ? err.message : "Download failed";
      dispatch({ type: "downloadFailed", key, message });
    }
  }, [state]);

  if (isChatter || !salesArchiveEnabled) return null;
  if (query.isError) {
    if (isForbiddenError(query.error)) return null;
    return (
      <section aria-label="Left Creators" className="max-w-shell mx-auto px-6 pb-8 pt-2">
        <div className="mb-4 flex items-center justify-between gap-4">
          <h2 className="text-[16px] font-semibold text-fg">Left Creators</h2>
        </div>
        <div role="alert" className="flex items-center justify-between gap-3 rounded-md border border-border bg-bg-elev-1 px-4 py-3 text-[13px] text-danger">
          <span>Could not load left Creator sales.</span>
          <IfButton onClick={() => void query.refetch()}>Retry</IfButton>
        </div>
      </section>
    );
  }
  if (!query.data?.creators?.length) return null;

  const creators = query.data.creators;

  return (
    <section aria-label="Left Creators" className="max-w-shell mx-auto px-6 pb-8 pt-2">
      <div className="mb-4 flex items-center justify-between gap-4">
        <h2 className="text-[16px] font-semibold text-fg">Left Creators</h2>
      </div>
      <div className="space-y-4">
        {creators.map((creator) => {
          const key = archiveKey(creator);
          const totals = creatorTotals(creator);
          const isExpanded = Boolean(state.expanded[key]);
          const isDownloading = Boolean(state.downloading[key]);
          const error = state.downloadError[key];

          return (
            <IfCard
              key={key}
              title={
                <span className="flex flex-wrap items-center gap-2">
                  <span>{creatorDisplayName(creator)}</span>
                  <span className="rounded bg-bg-elev-2 px-1.5 py-0.5 text-[11px] font-normal uppercase text-fg-dim">
                    {creator.platform}
                  </span>
                  <span className="text-[12px] font-normal text-fg-dim">
                    Left {formatLeftDate(creator.left_at)}
                  </span>
                </span>
              }
              extra={
                <div className="flex items-center gap-2">
                  <IfButton
                    icon={isExpanded ? ChevronDown : ChevronRight}
                    aria-expanded={isExpanded}
                    onClick={() => dispatch({ type: "toggleExpand", key })}
                  >
                    Chatter breakdown
                  </IfButton>
                  <IfButton
                    icon={Download}
                    disabled={isDownloading}
                    onClick={() => void handleDownload(creator)}
                  >
                    {isDownloading ? "Downloading..." : "Download CSV"}
                  </IfButton>
                </div>
              }
            >
              {error && (
                <p role="alert" className="mb-3 text-[13px] text-danger">
                  {error}
                </p>
              )}

              <div className="mb-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
                <div className="rounded-md border border-border bg-bg-elev-1 px-3 py-2">
                  <div className="text-[12px] text-fg-dim">Total sales</div>
                  <div className="text-[16px] font-semibold tabular-nums text-fg">
                    {totals.sales.toLocaleString("en-US")}
                  </div>
                </div>
                <div className="rounded-md border border-border bg-bg-elev-1 px-3 py-2">
                  <div className="text-[12px] text-fg-dim">Gross</div>
                  <div className="text-[16px] font-semibold tabular-nums text-fg">
                    {totals.byCurrency.length > 1
                      ? totals.byCurrency.map((b) => fmtMoney(b.gross_cents, b.currency)).join(" · ")
                      : fmtNative(totals.grossCents, totals.currency)}
                  </div>
                </div>
                <div className="rounded-md border border-border bg-bg-elev-1 px-3 py-2">
                  <div className="text-[12px] text-fg-dim">Net</div>
                  <div className="text-[16px] font-semibold tabular-nums text-fg">
                    {totals.byCurrency.length > 1
                      ? totals.byCurrency.map((b) => fmtNetNative(b.net_cents, b.sales, b.net_missing_count, b.currency)).join(" · ")
                      : fmtNetNative(totals.netCents, totals.sales, totals.netMissingCount, totals.currency)}
                  </div>
                </div>
                <div className="rounded-md border border-border bg-bg-elev-1 px-3 py-2">
                  <div className="text-[12px] text-fg-dim">OF net</div>
                  <div className="text-[16px] font-semibold tabular-nums text-fg">
                    {fmtPrice(totals.ofNetCents)}
                  </div>
                </div>
              </div>

              {creator.months.length > 0 && (
                <div className="overflow-x-auto">
                  <table className={IF_TABLE.table}>
                    <thead>
                      <tr>
                        <th className={cn(IF_TABLE.th, IF_TABLE.thDivider)}>Month</th>
                        <th className={cn(IF_TABLE.th, IF_TABLE.thDivider)}>Sales</th>
                        <th className={cn(IF_TABLE.th, IF_TABLE.thDivider)}>Revenue</th>
                        <th className={cn(IF_TABLE.th, IF_TABLE.thDivider)}>Gross</th>
                        <th className={cn(IF_TABLE.th, IF_TABLE.thDivider)}>Net</th>
                        <th className={cn(IF_TABLE.th, IF_TABLE.thDivider)}>OF net</th>
                      </tr>
                    </thead>
                    <tbody>
                      {creator.months.map((m) => {
                        const rowCur = m.currency ?? totals.currency;
                        return (
                          <tr key={`${m.month}:${rowCur ?? ""}`} className={IF_TABLE.row}>
                            <td className={cn(IF_TABLE.td, "whitespace-nowrap tabular-nums")}>
                              <span>{m.month}</span>
                              {m.mtd && (
                                <span className="ml-2 rounded bg-accent/15 px-1.5 py-0.5 text-[11px] font-medium text-accent">
                                  MTD
                                </span>
                              )}
                            </td>
                            <td className={cn(IF_TABLE.td, "tabular-nums")}>{m.sales.toLocaleString("en-US")}</td>
                            <td className={cn(IF_TABLE.td, "tabular-nums")}>{fmtNative(m.revenue_cents, rowCur)}</td>
                            <td className={cn(IF_TABLE.td, "tabular-nums")}>{fmtNative(m.gross_cents, rowCur)}</td>
                            <td className={cn(IF_TABLE.td, "tabular-nums")}>
                              {fmtNetNative(m.net_cents, m.sales, m.net_missing_count, rowCur)}
                            </td>
                            <td className={cn(IF_TABLE.td, "tabular-nums")}>{fmtPrice(m.of_net_cents)}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}

              {isExpanded && (
                <div className="mt-4 border-t border-border pt-4">
                  <h3 className="mb-2 text-[13px] font-medium text-fg-dim">Per-chatter breakdown</h3>
                  {creator.chatters.length === 0 ? (
                    <p className="text-[13px] text-fg-dim">No chatter sales recorded.</p>
                  ) : (
                    <div className="overflow-x-auto">
                      <table className={IF_TABLE.table}>
                        <thead>
                          <tr>
                            <th className={cn(IF_TABLE.th, IF_TABLE.thDivider)}>Month</th>
                            <th className={cn(IF_TABLE.th, IF_TABLE.thDivider)}>Chatter</th>
                            <th className={cn(IF_TABLE.th, IF_TABLE.thDivider)}>Sales</th>
                            <th className={cn(IF_TABLE.th, IF_TABLE.thDivider)}>Gross</th>
                            <th className={cn(IF_TABLE.th, IF_TABLE.thDivider)}>Net</th>
                          </tr>
                        </thead>
                        <tbody>
                          {creator.chatters.map((ch) => {
                            const rowCur = ch.currency ?? totals.currency;
                            return (
                              <tr key={`${ch.month}:${rowCur ?? ""}:${ch.employee_id ?? "unassigned"}`} className={IF_TABLE.row}>
                                <td className={cn(IF_TABLE.td, "whitespace-nowrap tabular-nums")}>
                                  <span>{ch.month}</span>
                                  {ch.mtd && (
                                    <span className="ml-2 rounded bg-accent/15 px-1.5 py-0.5 text-[11px] font-medium text-accent">
                                      MTD
                                    </span>
                                  )}
                                </td>
                                <td className={IF_TABLE.td}>{ch.employee_name || "Unassigned"}</td>
                                <td className={cn(IF_TABLE.td, "tabular-nums")}>{ch.sales.toLocaleString("en-US")}</td>
                                <td className={cn(IF_TABLE.td, "tabular-nums")}>{fmtNative(ch.gross_cents, rowCur)}</td>
                                <td className={cn(IF_TABLE.td, "tabular-nums")}>
                                  {fmtNetNative(ch.net_cents, ch.sales, ch.net_missing_count, rowCur)}
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              )}
            </IfCard>
          );
        })}
      </div>
    </section>
  );
}

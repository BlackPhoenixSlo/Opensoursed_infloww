"use client";

import { useEffect, useMemo, useReducer, useRef } from "react";

import { useQueryClient } from "@tanstack/react-query";
import { ChevronDown } from "lucide-react";

import { CreatorColumn } from "@/components/of-manager/CreatorColumn";
import ChatExportThread from "@/components/stats/ChatExportThread";
import { exportFileName, fanLabel, toJson, toTxt } from "@/components/stats/chatExportFormat";
import { fansNeedingPull, gatherThreads } from "@/components/stats/chatExportPull";
import {
  canExport, chatExportReducer, INITIAL_STATE, isPicked, isRunning, MAX_PICKS, openFan, PAGE_SIZE, runText, type RankedRow,
} from "@/components/stats/chatExportState";
import StatsRefreshButton from "@/components/stats/StatsRefreshButton";
import { AccountAvatarPicture } from "@/components/ui/AccountAvatarPicture";
import {
  EmptyState, IfBody, IfButton, IfHelp, IfInput, IfPager, IfSelect, InflowwPageHeader, type IfOption,
} from "@/components/ui/infloww";
import { TableSkeleton } from "@/components/ui/Skeleton";
import { useAccounts, useReportAccounts } from "@/hooks/useAccounts";
import {
  CHAT_PULL_POLL_MS, fetchChatPullStatuses, fetchChatThread, startChatPull, useChatExport,
} from "@/hooks/useStats";
import { currencySign, fmtDateShort, money } from "@/lib/format";
import { accountPlatform } from "@/lib/platform";
import { downloadBlob } from "@/lib/saveFile";
import { cn } from "@/lib/utils";

function Row({ row, accountId, open, picked, full, stale, onOpen, onPick }: {
  row: RankedRow; accountId: string; open: boolean; picked: boolean; full: boolean; stale: boolean;
  onOpen: () => void; onPick: () => void;
}) {
  const c = row.currency;
  return (
    <li className={cn("rounded-[10px] bg-bg-elev-1", open && "ring-1 ring-accent/40")}>
      <div className="flex items-start gap-3 px-3 py-2.5 md:px-4">
        <input type="checkbox" aria-label={`Pick ${fanLabel(row)}`} checked={picked} disabled={stale || (!picked && full)}
          onChange={onPick} className="mt-1 h-4 w-4 shrink-0 accent-accent" />
        <button type="button" onClick={onOpen} aria-expanded={open} disabled={stale}
          className="flex min-w-0 flex-1 items-start justify-between gap-2 text-left">
          <span className="min-w-0 space-y-0.5">
            <span className="flex min-w-0 flex-wrap items-baseline gap-x-2 text-[14px] text-fg">
              <span className="font-medium text-fg-dim">#{row.rank}</span>
              <span className="text-muted">{row.first_at ? fmtDateShort(row.first_at) : "—"}</span>
              <span className="truncate font-medium">{fanLabel(row)}</span>
            </span>
            <span className="flex flex-wrap gap-x-2 gap-y-0.5 text-[13px] text-fg-dim">
              <span>made <b className="font-medium text-ok">{money(row.made_cents, c)}</b></span>
              <span>· fan&apos;s lifetime {money(row.lifetime_cents, c)}</span>
              <span>· {row.msgs} msgs</span>
            </span>
            <span className="flex flex-wrap gap-1.5 pt-0.5 text-[11px]">
              {row.cut_at && <span className="rounded-full bg-info/15 px-1.5 text-info">start only · spent {money(row.chat_cents, c)} in chat</span>}
              {row.unverified_cents > 0 && (
                <span className="rounded-full bg-warn/15 px-1.5 text-warn">{money(row.unverified_cents, c)} unverified</span>
              )}
              {row.ai_sold && <span className="rounded-full bg-bg-elev-2 px-1.5 text-fg-dim">AI sold</span>}
              {row.pull === "queued" && <span className="rounded-full bg-accent/15 px-1.5 text-accent">queued</span>}
              {row.pull === "running" && <span className="rounded-full bg-accent/15 px-1.5 text-accent">pulling…</span>}
              {!row.pull && !row.history_complete && (
                <span className="rounded-full bg-bg-elev-2 px-1.5 text-fg-dim">partial history</span>
              )}
            </span>
          </span>
          <ChevronDown aria-hidden className={cn("mt-1 h-4 w-4 shrink-0 text-muted transition-transform", open && "rotate-180")} />
        </button>
      </div>
      {open && !stale && <ChatExportThread accountId={accountId} row={row} />}
    </li>
  );
}

export default function ChatExport() {
  const qc = useQueryClient();
  const accountsQ = useAccounts();
  const reportAccounts = useReportAccounts();
  const accounts = useMemo(() => reportAccounts.filter((a) => accountPlatform(a) === "onlyfans"), [reportAccounts]);
  const [s, dispatch] = useReducer(chatExportReducer, INITIAL_STATE);
  const accountId = s.scope && accounts.some((a) => a.id === s.scope) ? s.scope : accounts[0]?.id ?? "";
  const account = accounts.find((a) => a.id === accountId);
  const q = useChatExport(accountId, s.range.min, s.range.max, s.offset, PAGE_SIZE);

  const pickCreator = (id: string) => dispatch({ type: "creator", id });
  const foreign = !!q.data && q.data.account_id !== accountId;
  const stale = q.isPlaceholderData;
  const rows: RankedRow[] = (foreign ? [] : q.data?.rows ?? []).map((r, i) => ({ ...r, rank: s.offset + i + 1 }));
  const picks = s.scope === accountId ? s.picks : [];
  const full = picks.length >= MAX_PICKS;
  const open = openFan(s, accountId);
  const range = s.range;

  const activeRun = useRef<AbortController | null>(null);
  useEffect(() => () => activeRun.current?.abort(), []);

  const runExport = async () => {
    if (activeRun.current || !canExport(s, accountId)) return;
    const controller = new AbortController();
    activeRun.current = controller;
    const ordered = [...picks].sort((a, b) => a.rank - b.rank);
    const need = fansNeedingPull(ordered);
    try {
      dispatch({ type: "runStart", total: ordered.length, need: need.length });
      const { threads, skipped } = await gatherThreads(ordered.map((row) => ({ rank: row.rank, row })), {
        start: (ids, signal) => startChatPull(accountId, ids, signal).finally(() => {
          if (!signal.aborted) void qc.invalidateQueries({ queryKey: ["stats", "chat-export", accountId] });
        }),
        statuses: (ids, signal) => fetchChatPullStatuses(accountId, ids, signal),
        page: (row, after, signal) => fetchChatThread(accountId, row.fan_id, row.cut_at, after, 1000, signal),
        wait: () => new Promise((r) => setTimeout(r, CHAT_PULL_POLL_MS)),
        pulling: (settled, current) => dispatch({ type: "runPulling", settled, current }),
        step: (done, row) => dispatch({ type: "runStep", done, current: fanLabel(row) }),
      }, { need, signal: controller.signal });
      if (controller.signal.aborted) return;
      void qc.invalidateQueries({ queryKey: ["stats", "chat-export", accountId] });
      if (threads.length) {
        const name = account?.nickname || accountId;
        const now = new Date();
        downloadBlob(exportFileName(name, "txt", now), new Blob([toTxt(threads, skipped)], { type: "text/plain;charset=utf-8" }));
        downloadBlob(exportFileName(name, "json", now),
          new Blob([toJson(accountId, range, threads, skipped)], { type: "application/json" }));
      }
      dispatch({
        type: "runDone", exported: threads.length, partial: threads.filter((t) => !t.complete).length,
        skipped: skipped.map((x) => `${fanLabel(x.row)} (${x.reason})`),
      });
    } catch (error) {
      if (!controller.signal.aborted) throw error;
    } finally {
      activeRun.current = null;
    }
  };

  const phoneOptions: IfOption[] = accounts.map((a) => ({
    value: a.id,
    text: a.nickname || a.id,
    label: (
      <span className="flex min-w-0 items-center gap-2">
        <span className="block h-5 w-5 shrink-0 overflow-hidden rounded-full">
          <AccountAvatarPicture account={a} letters={1} initialClassName="text-[10px] font-medium" />
        </span>
        <span className="truncate">{a.nickname || a.id}</span>
      </span>
    ),
  }));
  const running = isRunning(s);
  const currency = foreign || stale ? null : q.data?.currency;
  const unit = currency ? currencySign(currency) : undefined;
  const status = runText(s.run);
  const apply = () => dispatch({ type: "apply" });
  const onKey = (e: React.KeyboardEvent) => { if (e.key === "Enter") apply(); };

  return (
    <div className="flex min-h-full min-w-0 flex-col">
      <InflowwPageHeader title="Chat export" actions={<StatsRefreshButton />} />
      <div className="flex min-w-0 flex-1" style={{ ["--shell-top" as string]: "calc(var(--chrome-top) + 48px)" }}>
        <CreatorColumn accounts={accounts} value={accountId} onChange={pickCreator} className="md:flex border-r border-border" />
        <IfBody className="min-w-0 flex-1 space-y-4 max-md:px-3 md:h-[calc(var(--vvh)-var(--shell-top))] md:overflow-y-auto">
          {accounts.length > 0 && (
            <IfSelect aria-label="Creator" className="w-full md:hidden" searchable value={accountId}
              onChange={pickCreator} options={phoneOptions} />
          )}
          <div className="space-y-1">
            <div className="flex flex-wrap items-end gap-3">
              <label className="flex flex-col gap-1 text-[12px] text-muted">
                {unit ? `Min spend (${unit})` : "Min spend"}
                <IfInput inputMode="decimal" aria-label="Min spend" className="w-24" value={s.minText}
                  onChange={(e) => dispatch({ type: "edit", field: "minText", value: e.target.value })}
                  onBlur={apply} onKeyDown={onKey} />
              </label>
              <label className="flex flex-col gap-1 text-[12px] text-muted">
                {unit ? `Max spend (${unit})` : "Max spend"}
                <IfInput inputMode="decimal" aria-label="Max spend" className="w-24" value={s.maxText}
                  onChange={(e) => dispatch({ type: "edit", field: "maxText", value: e.target.value })}
                  onBlur={apply} onKeyDown={onKey} />
              </label>
              <div className="ml-auto flex flex-wrap items-center gap-2 max-sm:ml-0 max-sm:w-full">
                <IfButton onClick={() => dispatch({ type: "pickAll", rows, creator: accountId })}
                  disabled={running || stale || full || !rows.length}>
                  Pick page
                </IfButton>
                {picks.length > 0 && (
                  <IfButton variant="link" onClick={() => dispatch({ type: "clearPicks" })} disabled={running}>Clear</IfButton>
                )}
                <IfButton variant="primary" onClick={() => void runExport()} disabled={!canExport(s, accountId)}
                  className="max-sm:flex-1">
                  Export {picks.length || ""} {picks.length === 1 ? "chat" : "chats"}
                </IfButton>
              </div>
            </div>
            {s.rangeError ? (
              <IfHelp className="text-err">{s.rangeError}</IfHelp>
            ) : (
              <IfHelp>
                1:1 chat tips and PPVs only; mass, welcome and follow-up sales left out. Bigger fans come after, cut where
                spend passed your max. Pick up to {MAX_PICKS}.
              </IfHelp>
            )}
            {status && (
              <p role="status" className={cn("flex items-center gap-2 text-[13px]",
                running ? "text-accent" : s.run.phase === "done" && s.run.skipped.length ? "text-warn" : "text-ok")}>
                {status}
                {!running && <IfButton variant="link" className="h-auto text-[13px]" onClick={() => dispatch({ type: "runDismiss" })}>
                  OK</IfButton>}
              </p>
            )}
          </div>
          {accountsQ.isPending || ((q.isPending || foreign) && accountId) ? (
            <TableSkeleton rows={6} />
          ) : !accountId ? (
            <EmptyState text="No OnlyFans creators to export" />
          ) : q.isError ? (
            <EmptyState kind="error" text="Could not load chats" onRetry={() => void q.refetch()} />
          ) : !rows.length ? (
            <EmptyState text="No fans spent in this range" />
          ) : (
            <>
              <ol aria-label="Fans" aria-busy={stale} className={cn("space-y-2", stale && "opacity-60")}>
                {rows.map((r) => (
                  <Row key={String(r.fan_id)} row={r} accountId={accountId}
                    open={open !== null && String(open) === String(r.fan_id)} picked={isPicked(s, accountId, r.fan_id)}
                    full={full} stale={stale}
                    onOpen={() => dispatch({ type: "toggleOpen", fanId: r.fan_id, creator: accountId })}
                    onPick={() => dispatch({ type: "togglePick", row: r, creator: accountId })} />
                ))}
              </ol>
              <IfPager page={Math.floor(s.offset / PAGE_SIZE) + 1} size={PAGE_SIZE} total={q.data?.total ?? 0}
                noun="fans" onPage={(p) => dispatch({ type: "page", offset: (p - 1) * PAGE_SIZE })} />
            </>
          )}
        </IfBody>
      </div>
    </div>
  );
}

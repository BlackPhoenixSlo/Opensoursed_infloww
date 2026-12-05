"use client";

import { useEffect, useRef, useState } from "react";

import { useQueryClient } from "@tanstack/react-query";

import { pullFullHistory, type PullOutcome } from "@/components/stats/chatExportPull";
import { IfButton } from "@/components/ui/infloww";
import { Skeleton } from "@/components/ui/Skeleton";
import { rescrapeNow, useChatThread, type ChatExportRow, type ChatThreadMsg } from "@/hooks/useStats";
import { cn } from "@/lib/utils";
import { fmtDateTime, money } from "@/lib/format";

type PullState = { phase: "idle" | "pulling" } | PullOutcome;

const PULL_NOTE: Record<"stalled" | "error", string> = {
  stalled: "OnlyFans gave no older messages; showing what we have.",
  error: "Could not pull the full chat",
};

function Chip({ className, children }: { className?: string; children: React.ReactNode }) {
  return <span className={cn("rounded-full px-1.5 py-px text-[11px] leading-4", className)}>{children}</span>;
}

function Bubble({ m, currency }: { m: ChatThreadMsg; currency: string }) {
  const out = m.dir === "out";
  const priced = m.price_cents > 0 && !m.tip;
  return (
    <li data-msg-id={m.id} className={cn("flex flex-col gap-0.5", out ? "items-end" : "items-start")}>
      <div className={cn(
        "max-w-[85%] whitespace-pre-wrap break-words rounded-2xl px-3 py-1.5 text-[14px] md:max-w-[70%]",
        out ? "rounded-br-md bg-accent text-white" : "rounded-bl-md bg-[var(--inf-bubble-in,var(--color-bg-elev-1))] text-fg",
        m.unsent && "opacity-60 line-through",
      )}>
        {m.body || (m.n_media ? "" : "…")}
        {m.n_media > 0 && <span className={cn("block text-[12px]", out ? "text-white/80" : "text-muted")}>
          {m.n_media} media</span>}
      </div>
      <div className="flex flex-wrap items-center gap-1 px-1 text-[11px] text-muted">
        <span>{fmtDateTime(m.at)}</span>
        {priced && (
          <Chip className={m.bought ? "bg-ok/15 text-ok" : "bg-bg-elev-2 text-fg-dim"}>
            {money(m.price_cents, currency)} {m.bought ? "bought" : "not bought"}
          </Chip>
        )}
        {m.tip && <Chip className="bg-warn/15 text-warn">tip</Chip>}
        {m.mass && <Chip className="bg-bg-elev-2 text-fg-dim">mass</Chip>}
        {m.ai && <Chip className="bg-info/15 text-info">AI</Chip>}
      </div>
    </li>
  );
}

export default function ChatExportThread({ accountId, row }: { accountId: string; row: ChatExportRow }) {
  const qc = useQueryClient();
  const q = useChatThread(accountId, row.fan_id, row.cut_at, true);
  const [pull, setPull] = useState<PullState>({ phase: "idle" });
  const started = useRef(false);

  useEffect(() => {
    if (row.history_complete || started.current) return;
    started.current = true;
    let alive = true;
    setPull({ phase: "pulling" });
    void pullFullHistory(() => rescrapeNow(accountId, row.fan_id), () => alive).then((out) => {
      if (!alive) return;
      setPull(out);
      void qc.invalidateQueries({ queryKey: ["stats", "chat-export-thread", accountId, row.fan_id] });
      void qc.invalidateQueries({ queryKey: ["stats", "chat-export", accountId] });
    });
    return () => { alive = false; started.current = false; };
  }, [accountId, row.fan_id, row.history_complete, qc]);

  const messages = q.data?.pages.flatMap((p) => p.messages) ?? [];
  const currency = q.data?.pages[0]?.currency ?? row.currency;

  return (
    <div className="space-y-3 rounded-b-[10px] border-t border-border bg-bg px-3 py-3 md:px-4">
      {"phase" in pull && pull.phase === "pulling" && (
        <p role="status" className="text-[13px] text-accent">Pulling full chat…</p>
      )}
      {"kind" in pull && pull.kind !== "complete" && (
        <p role="status" className="text-[13px] text-warn">
          {pull.kind === "error" ? `${PULL_NOTE.error}: ${pull.reason}` : PULL_NOTE.stalled}
        </p>
      )}
      {q.isPending ? (
        <div className="space-y-2"><Skeleton className="h-8 w-2/3" /><Skeleton className="ml-auto h-8 w-1/2" /></div>
      ) : q.isError ? (
        <p className="text-[13px] text-err">Could not load this chat.</p>
      ) : messages.length === 0 ? (
        <p className="text-[13px] text-muted">No messages stored for this fan yet.</p>
      ) : (
        <ol aria-label="Chat" className="space-y-2">
          {messages.map((m) => <Bubble key={m.id} m={m} currency={currency} />)}
        </ol>
      )}
      {q.hasNextPage && (
        <div className="flex justify-center">
          <IfButton onClick={() => void q.fetchNextPage()} disabled={q.isFetchingNextPage}>
            {q.isFetchingNextPage ? "Loading…" : "Load more"}
          </IfButton>
        </div>
      )}
      {row.cut_at && !q.hasNextPage && messages.length > 0 && (
        <p className="text-center text-[12px] text-muted">Cut here: spend passed your max.</p>
      )}
    </div>
  );
}

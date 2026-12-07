"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { useQueryClient } from "@tanstack/react-query";

import { foldMass, massHidden } from "@/components/stats/chatExportFormat";
import { PULL_NOTE, RETRYABLE } from "@/components/stats/chatExportPull";
import { IfButton } from "@/components/ui/infloww";
import { Skeleton } from "@/components/ui/Skeleton";
import { startChatPull, useChatThread, type ChatExportRow, type ChatThreadMsg } from "@/hooks/useStats";
import { cn } from "@/lib/utils";
import { fmtDateTime, money } from "@/lib/format";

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
        {m.ai && <Chip className="bg-info/15 text-info">AI</Chip>}
      </div>
    </li>
  );
}

export default function ChatExportThread({ accountId, row }: { accountId: string; row: ChatExportRow }) {
  const qc = useQueryClient();
  const q = useChatThread(accountId, row.fan_id, row.cut_at, true);
  const [failed, setFailed] = useState(false);
  const started = useRef(false);
  const seen = useRef(`${row.msgs}|${row.pull}`);

  const start = useCallback(() => {
    setFailed(false);
    startChatPull(accountId, [row.fan_id])
      .catch(() => setFailed(true))
      .finally(() => void qc.invalidateQueries({ queryKey: ["stats", "chat-export", accountId] }));
  }, [accountId, row.fan_id, qc]);

  useEffect(() => {
    if (row.history_complete || row.pull || row.pull_result || started.current) return;
    started.current = true;
    start();
  }, [row.history_complete, row.pull, row.pull_result, start]);

  useEffect(() => {
    const now = `${row.msgs}|${row.pull}`;
    if (seen.current === now) return;
    seen.current = now;
    void qc.invalidateQueries({ queryKey: ["stats", "chat-export-thread", accountId, row.fan_id] });
  }, [row.msgs, row.pull, accountId, row.fan_id, qc]);

  const messages = q.data?.pages.flatMap((p) => p.messages) ?? [];
  const currency = q.data?.pages[0]?.currency ?? row.currency;
  const result = failed && row.pull_result !== "session_expired" ? "error" : row.pull_result;
  const note = row.pull || row.history_complete ? null
    : result && result !== "complete" && result !== "gone" ? PULL_NOTE[result] : null;

  return (
    <div className="space-y-3 rounded-b-[10px] border-t border-border bg-bg px-3 py-3 md:px-4">
      {row.pull && (
        <p role="status" className="text-[13px] text-accent">
          {row.pull === "running" ? "Pulling full chat…" : "Waiting to pull the full chat…"}
        </p>
      )}
      {note && (
        <p role="status" className="flex flex-wrap items-center gap-2 text-[13px] text-warn">
          {note}
          {RETRYABLE.has(result) && (
            <IfButton variant="link" className="h-auto text-[13px]" onClick={start}>Try again</IfButton>
          )}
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
          {foldMass(messages).map((it, i) => it.kind === "msg" ? <Bubble key={it.m.id} m={it.m} currency={currency} /> : (
            <li key={`mass-${i}`} className="text-center text-[12px] text-muted">{fmtDateTime(it.at)} · {massHidden(it.n)}</li>
          ))}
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

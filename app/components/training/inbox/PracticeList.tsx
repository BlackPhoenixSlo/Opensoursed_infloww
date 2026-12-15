"use client";


import Link from "next/link";
import { ListFilter, Plus } from "lucide-react";
import { useCallback, useState } from "react";

import { FanRow } from "@/components/chat/FanRow";
import { ICON_BUTTON } from "@/components/chat/MenuParts";
import { MP } from "@/lib/messagesPro";
import { useTrainingSessions, type SessionRow } from "@/lib/training";
import { cn } from "@/lib/utils";
import { PRACTICE_ACCOUNT, toChatItem } from "./adapt";

type Filter = "all" | "active" | "scored";
const FILTERS: [Filter, string][] = [["all", "All"], ["active", "In progress"], ["scored", "Scored"]];
const noop = () => {};

const done = (r: SessionRow) => r.status === "scored" || r.status === "ended";

export function PracticeList({ currentId, fanLabel, onOpen }: {
  currentId: string;
  fanLabel: (id: string) => string;
  onOpen: (id: string) => void;
}) {
  const sessionsQ = useTrainingSessions();
  const [filter, setFilter] = useState<Filter>("all");
  const [now] = useState(() => Date.now());
  const rows = (sessionsQ.data ?? []).filter((r) => (filter === "all" ? true : filter === "scored" ? done(r) : !done(r)));
  const open = useCallback((sel: { fanId: string | number }) => onOpen(String(sel.fanId)), [onOpen]);
  return (
    <div className="flex flex-col h-full min-h-0 bg-[var(--inf-pane,var(--color-panel))]">
      <div role="group" aria-label="Practice chats header"
        className={cn(MP.fanList.head, "flex items-center border-[var(--inf-rule,var(--color-border))]")}>
        <h2 className={cn(MP.fanList.title, "flex-1 min-w-0 truncate")}>Practice chats</h2>
        <Link href="/training" aria-label="New practice chat" title="New practice chat"
          className={cn(MP.fanList.iconButton, ICON_BUTTON, "text-fg-dim hover:text-fg hover:bg-bg-elev-1")}>
          <Plus aria-hidden className={MP.fanList.iconButtonIcon} />
        </Link>
      </div>
      <div className={cn(MP.fanList.buttons, "flex")}>
        <Link href="/training"
          className={cn(MP.fanList.button, "flex flex-1 items-center justify-center bg-accent text-white hover:bg-accent-hover")}>
          <Plus aria-hidden className={MP.fanList.buttonIcon} />
          New Practice Chat
        </Link>
      </div>
      <div className={cn(MP.fanList.filters, "flex items-center")}>
        <div className="flex-1" />
        <div className={cn(MP.fanList.sort, "flex items-center text-fg-dim")}>
          Newest first
          <ListFilter aria-hidden className={MP.fanList.sortIcon} />
        </div>
      </div>
      <div role="group" aria-label="Filter chats" className={cn(MP.fanList.chips, "flex items-center")}>
        {FILTERS.map(([id, label]) => (
          <button key={id} type="button" aria-pressed={filter === id} onClick={() => setFilter(id)}
            className={cn(MP.fanList.chip, "shrink-0 inline-flex items-center whitespace-nowrap transition-colors",
              filter === id ? "bg-accent text-white"
                : "bg-[var(--inf-chip,var(--color-bg-elev-2))] text-fg hover:bg-[var(--inf-chip-hover,var(--color-border-light))]")}>
            {label}
          </button>
        ))}
      </div>
      <div className="flex-1 min-h-0 overflow-y-auto">
        {rows.map((r) => {
          const chat = toChatItem(r, r.fan_name || fanLabel(r.fan_type));
          return (
            <div key={r.id} className="contents" onContextMenuCapture={(e) => { e.stopPropagation(); }}>
              <FanRow chat={chat} accountId={PRACTICE_ACCOUNT} profile={undefined}
                totalSpendCents={r.sales_cents ?? 0} spendCurrency="USD" subscriptionStatus={null} expiredAt={null}
                lastPurchase={null} lastPpvPurchase={null}
                selected={String(r.id) === currentId} oweDot={false} account={null} now={now}
                onSelect={open} schedulePrefetch={noop} cancelPrefetch={noop} prefetchNow={noop} selectedRowRef={noop} />
            </div>
          );
        })}
        <div className={cn(MP.fanList.empty, "text-center text-fg-dim")}>
          {sessionsQ.isLoading ? "Loading…" : rows.length === 0 ? "No practice chats here." : "End of inbox."}
        </div>
      </div>
    </div>
  );
}

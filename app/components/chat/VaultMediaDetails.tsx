"use client";


import { useEffect, useId, useRef, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";

import VaultPreviewMedia from "@/components/vault/VaultPreviewMedia";
import { askText, paidText } from "@/components/chat/vaultTileStatus";
import UnsendMessageButton from "@/components/messages/UnsendMessageButton";
import {
  type FanVaultEntry, type FanVaultHistoryResp, syncFanVaultHistory, vaultHistoryKey,
} from "@/hooks/useFanVaultHistory";
import { isValidFanId, type FanId } from "@/lib/fanId";
import { fmtDateTime, fmtDuration, fmtPrice } from "@/lib/format";
import { type VaultMedia } from "@/lib/relay";

export interface VaultMediaDetailsProps {
  media: VaultMedia;
  accountId: string | null;
  fanId: FanId | null;
  entry: FanVaultEntry | null | undefined;
  onWall: boolean;
  wallCents: number;
  tags: string[];
  atHistory: boolean;
  onExpand: () => void;
  onClose: () => void;
}

export function VaultMediaDetails({
  media: m, accountId, fanId, entry, onWall, wallCents, tags, atHistory, onExpand, onClose,
}: VaultMediaDetailsProps) {
  const historyRef = useRef<HTMLElement | null>(null);
  const historyHeadingId = useId();
  useEffect(() => {
    if (atHistory) historyRef.current?.scrollIntoView({ block: "start" });
  }, [atHistory, m.id]);

  const facts: Array<[string, string]> = [
    ["Type", m.type],
    ["Duration", fmtDuration(m.duration) || "—"],
    ["Created", fmtDateTime(m.createdAt ?? null)],
    ["Tags", tags.join(", ") || "—"],
    // The relay stores no per-media note.
    ["Notes", "—"],
  ];
  const qc = useQueryClient();
  const unsendId = entry && !entry.was_purchased && isValidFanId(entry.last_message_id) ? entry.last_message_id : null;
  const recheck = async (): Promise<string | null> => {
    const { ok } = await syncFanVaultHistory(qc, accountId, fanId);
    const key = vaultHistoryKey(accountId, fanId);
    await qc.refetchQueries({ queryKey: key, exact: true });
    const now = qc.getQueryData<FanVaultHistoryResp>(key)?.by_media[String(m.id)];
    if (!ok) return "Still checking purchases, try again";
    return now && !now.was_purchased && now.last_message_id === unsendId ? null : "This send changed, check it again";
  };
  const history: Array<[string, ReactNode]> = [
    ["Purchased", entry === undefined
      ? "—"
      : entry?.was_purchased
      ? `Yes · ${fmtDateTime(entry.last_purchase_at)} · ${paidText(entry)}`
      : "No"],
    ["Sent (free or paid)", entry === undefined
      ? "—"
      : entry === null
      ? "0"
      : (
        <>
          {`${entry.send_count}× · ${fmtDateTime(entry.last_sent_at)} · ${entry.last_price_cents > 0 ? askText(entry) : "Free"}`}
          {unsendId != null && accountId && fanId != null && (
            <UnsendMessageButton
              row={{ account_id: accountId, fan_id: fanId, message_id: unsendId, sent_at: entry.last_sent_at }}
              recheck={recheck}
            />
          )}
        </>
      )],
    ["Unsent (free or paid)", "—"],
    ["Posted in feed", onWall ? `Yes · ${wallCents > 0 ? fmtPrice(wallCents) : "Free"}` : "No"],
  ];

  return (
    <aside
      role="dialog"
      aria-label="Media details"
      className="absolute inset-y-0 right-0 z-10 w-full md:w-[430px] flex flex-col border-l border-border bg-panel shadow-2xl"
    >
      <header className="flex items-center gap-2 px-3 py-2 border-b border-border shrink-0">
        <h3 className="text-sm font-medium">Media details</h3>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close media details"
          title="Close (Esc)"
          className="ml-auto w-9 h-9 md:w-7 md:h-7 grid place-items-center rounded-md border border-border text-fg-dim hover:text-fg hover:bg-bg-elev-1"
        >
          ✕
        </button>
      </header>
      <div className="flex-1 min-h-0 overflow-y-auto p-3 space-y-3">
        {accountId && <VaultPreviewMedia media={m} accountId={accountId} onExpand={onExpand} />}
        <DetailsList rows={facts} />
        <section ref={historyRef} aria-labelledby={historyHeadingId} className="space-y-1.5">
          <h4 id={historyHeadingId} className="text-xs font-semibold text-fg-dim uppercase tracking-wide">
            Price history
          </h4>
          <DetailsList rows={history} />
        </section>
      </div>
    </aside>
  );
}

function DetailsList({ rows }: { rows: Array<[string, ReactNode]> }) {
  return (
    <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
      {rows.map(([label, value]) => (
        <div key={label} className="contents">
          <dt className="text-fg-dim">{label}</dt>
          <dd className="tabular-nums">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

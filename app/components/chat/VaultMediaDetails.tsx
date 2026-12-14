"use client";


import { useEffect, useId, useRef, useState } from "react";

import VaultItemModal from "@/components/vault/VaultItemModal";
import VaultPreviewMedia from "@/components/vault/VaultPreviewMedia";
import { askText, paidText } from "@/components/chat/vaultTileStatus";
import { type FanVaultEntry } from "@/hooks/useFanVaultHistory";
import { fmtDateTime, fmtDuration, fmtPrice } from "@/lib/format";
import { type VaultMedia, type VaultMediaAi } from "@/lib/relay";

export interface VaultMediaDetailsProps {
  media: VaultMedia;
  accountId: string | null;
  entry: FanVaultEntry | null | undefined;
  onWall: boolean;
  wallCents: number;
  tags: string[];
  atHistory: boolean;
  onSaved: (fields: VaultMediaAi) => void;
  onExpand: () => void;
  onClose: () => void;
}

export function VaultMediaDetails({
  media: m, accountId, entry, onWall, wallCents, tags, atHistory, onSaved, onExpand, onClose,
}: VaultMediaDetailsProps) {
  const [editing, setEditing] = useState(false);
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
    ["Notes", m._ai?.notes || "—"],
    ["Suggested price", fmtPrice(m._ai?.suggested_price_cents)],
  ];
  const history: Array<[string, string]> = [
    ["Purchased", entry === undefined
      ? "—"
      : entry?.was_purchased
      ? `Yes · ${fmtDateTime(entry.last_purchase_at)} · ${paidText(entry)}`
      : "No"],
    ["Sent (free or paid)", entry === undefined
      ? "—"
      : entry === null
      ? "0"
      : `${entry.send_count}× · ${fmtDateTime(entry.last_sent_at)} · ${entry.last_price_cents > 0 ? askText(entry) : "Free"}`],
    // fan-history returns no message id, so nothing can be unsent.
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
        {accountId && m._ai && (
          <button type="button" onClick={() => setEditing(true)} className="text-sm text-accent">
            Edit media details
          </button>
        )}
        <section ref={historyRef} aria-labelledby={historyHeadingId} className="space-y-1.5">
          <h4 id={historyHeadingId} className="text-xs font-semibold text-fg-dim uppercase tracking-wide">
            Price history
          </h4>
          <DetailsList rows={history} />
          {!!entry?.send_count && <p className="text-xs text-fg-dim">Each send price covers the whole message.</p>}
        </section>
      </div>
      {editing && accountId && <VaultItemModal media={m} accountId={accountId} prev={null} next={null}
        keysOff={false} onStep={() => {}} onClose={() => setEditing(false)} onEscape={() => setEditing(false)}
        onExpand={onExpand} onSaved={(item) => onSaved(item as VaultMediaAi)} describeSlot={null} />}
    </aside>
  );
}

function DetailsList({ rows }: { rows: Array<[string, string]> }) {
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

"use client";

import { memo } from "react";

import { aiCaptionFor } from "@/components/chat/vaultAiCaption";
import { type Tile } from "@/components/vault/vaultManageActions";
import { type ThumbRetry } from "@/hooks/useThumbAutoRefresh";
import { type VaultMediaStat } from "@/hooks/useVaultMediaStats";
import { fmtDuration } from "@/lib/format";
import { thumbWidth, withThumbParams } from "@/lib/mediaUrl";
import { type VaultMedia } from "@/lib/relay";
import { cn } from "@/lib/utils";

export interface VaultMediaTableProps {
  items: readonly Tile[];
  statsByMedia?: Record<string, VaultMediaStat>;
  thumbs: ThumbRetry;
  previewId: number | null;
  selectMode: boolean;
  selected: ReadonlyMap<number, VaultMedia>;
  onClick: (m: Tile) => void;
  onCheck: (m: VaultMedia) => void;
  onPointerEnter?: () => void;
}

const VaultMediaTable = memo(function VaultMediaTable({
  items,
  statsByMedia,
  thumbs,
  previewId,
  selectMode,
  selected,
  onClick,
  onCheck,
  onPointerEnter,
}: VaultMediaTableProps) {
  return (
    <div className="overflow-x-auto" onPointerEnter={onPointerEnter}>
      <table aria-label="Vault media" className="w-full border-collapse text-left text-sm">
        <thead>
          <tr className="border-b border-border text-xs font-medium text-fg-dim">
            {selectMode && <th className="w-8 py-2 pl-2 pr-1" aria-label="Selected" />}
            <th className="w-14 py-2 px-2">Media</th>
            <th className="py-2 px-2">Type</th>
            <th className="py-2 px-2">Caption / ID</th>
            <th className="py-2 px-2 text-right">Sent</th>
            <th className="py-2 px-2 text-right">Unlock %</th>
          </tr>
        </thead>
        <tbody>
          {items.map((m) => {
            const thumb = thumbs.tile(m);
            const thumbSrc = thumb.src ? withThumbParams(thumb.src, thumbWidth(40), "cover") : "";
            const dur = fmtDuration(m.duration);
            const stats = statsByMedia?.[String(m.id)];
            const saved = (m as Tile)._ai?.suggested_caption;
            const captionText = (typeof saved === "string" && saved.trim()) || aiCaptionFor(m)?.text;
            const isChecked = selected.has(m.id);
            const isActive = previewId === m.id || isChecked;
            const handleRowClick = () => {
              if (selectMode) onCheck(m);
              else onClick(m);
            };
            return (
              <tr
                key={m.id}
                onClick={handleRowClick}
                aria-selected={isActive}
                title={`#${m.id} · ${m.type}${dur ? ` · ${dur}` : ""}`}
                className={cn(
                  "border-b border-border/60 cursor-pointer transition-colors",
                  isActive ? "bg-accent/10" : "hover:bg-bg-elev-1",
                )}
              >
                {selectMode && (
                  <td className="py-1.5 pl-2 pr-1 align-middle">
                    <span
                      aria-hidden
                      className={cn(
                        "inline-grid w-4 h-4 rounded-full border-2 place-items-center text-[10px]",
                        isChecked ? "bg-accent border-accent text-white" : "border-fg-dim/50 text-transparent",
                      )}
                    >
                      ✓
                    </span>
                  </td>
                )}
                <td className="py-1.5 px-2 align-middle">
                  <div className="w-10 h-10 rounded overflow-hidden bg-bg-elev-1 border border-border grid place-items-center shrink-0">
                    {thumbSrc ? (
                      // eslint-disable-next-line @next/next/no-img-element
                      <img
                        src={thumbSrc}
                        alt=""
                        aria-hidden
                        loading="lazy"
                        decoding="async"
                        onError={thumb.onError}
                        className="w-full h-full object-cover"
                      />
                    ) : (
                      <span className="text-[10px] text-fg-dim">{m.type}</span>
                    )}
                  </div>
                </td>
                <td className="py-1.5 px-2 align-middle whitespace-nowrap text-xs text-fg">
                  <span className="capitalize">{m.type}</span>
                  {dur && <span className="ml-1.5 text-fg-dim tabular-nums">{dur}</span>}
                </td>
                <td className="py-1.5 px-2 align-middle max-w-[320px]">
                  {captionText ? (
                    <div className="min-w-0">
                      <div className="truncate text-fg">{captionText}</div>
                      <div className="text-xs text-fg-dim tabular-nums">#{m.id}</div>
                    </div>
                  ) : (
                    <span className="text-fg-dim tabular-nums">#{m.id}</span>
                  )}
                </td>
                <td className="py-1.5 px-2 align-middle text-right tabular-nums text-fg">
                  {stats && stats.sent > 0 ? stats.sent : "—"}
                </td>
                <td className="py-1.5 px-2 align-middle text-right tabular-nums text-fg">
                  {stats && stats.unlock_rate != null ? `${Math.round(stats.unlock_rate * 100)}%` : "—"}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
});

export default VaultMediaTable;

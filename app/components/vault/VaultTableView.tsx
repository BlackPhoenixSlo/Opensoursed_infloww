"use client";

import { Eye, Play } from "lucide-react";

import { type Tile } from "@/components/vault/vaultManageActions";
import { type ThumbRetry } from "@/hooks/useThumbAutoRefresh";
import { fmtDuration } from "@/lib/format";
import { type VaultMedia } from "@/lib/relay";
import { cn } from "@/lib/utils";

function itemTitle(m: Tile): string {
  const ai = m._ai;
  for (const key of ["caption", "description", "video_description"] as const) {
    const v = ai?.[key];
    if (typeof v === "string" && v.trim()) return v.trim();
  }
  return `#${m.id}`;
}

function itemTags(m: Tile): string[] {
  const raw = m._ai?.tags;
  return Array.isArray(raw) ? raw.filter((t): t is string => typeof t === "string" && t.length > 0) : [];
}

function itemPriceStats(m: Tile): string {
  const ai = m._ai;
  const parts: string[] = [];
  const cents = ai?.suggested_price_cents;
  if (typeof cents === "number" && Number.isFinite(cents)) {
    parts.push(`$${(cents / 100).toFixed(cents % 100 === 0 ? 0 : 2)}`);
  }
  const jevAi = ai?.jev_ai as { lane?: unknown } | undefined;
  const fieldsJev = (ai?.fields as { _jev?: { lane?: unknown } } | undefined)?._jev;
  const lane = jevAi?.lane ?? fieldsJev?.lane;
  if (typeof lane === "string" && lane.trim()) parts.push(lane.trim());
  return parts.join(" · ") || "—";
}

function itemDate(iso?: string): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

export default function VaultTableView({
  items,
  selectedIds,
  previewId,
  selectMode,
  thumbs,
  onSelect,
  onCheck,
  onPlay,
}: {
  items: Tile[];
  selectedIds: ReadonlySet<number>;
  previewId: number | null;
  selectMode: boolean;
  thumbs: ThumbRetry;
  onSelect: (m: Tile) => void;
  onCheck: (m: VaultMedia) => void;
  onPlay: (m: VaultMedia) => void;
}) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left border-collapse text-sm">
        <thead>
          <tr className="border-b border-border text-xs text-fg-dim">
            <th className="w-9 py-2 pl-2 pr-1 font-medium">
              <span className="sr-only">Select</span>
            </th>
            <th className="w-14 py-2 px-2 font-medium">Thumb</th>
            <th className="py-2 px-2 font-medium">Title / Note</th>
            <th className="py-2 px-2 font-medium whitespace-nowrap">Type / Duration</th>
            <th className="py-2 px-2 font-medium">Tags</th>
            <th className="py-2 px-2 font-medium whitespace-nowrap">Price / Stats</th>
            <th className="py-2 pl-2 pr-2 font-medium text-right whitespace-nowrap">Actions</th>
          </tr>
        </thead>
        <tbody>
          {items.map((m) => {
            const thumb = thumbs.tile(m);
            const checked = selectedIds.has(m.id);
            const isPreview = previewId === m.id;
            const dur = fmtDuration(m.duration);
            const title = itemTitle(m);
            const tags = itemTags(m);
            const date = itemDate(m.createdAt);
            const isVideo = m.type === "video";
            return (
              <tr
                key={m.id}
                onClick={() => (selectMode ? onCheck(m) : onSelect(m))}
                className={cn(
                  "border-b border-border/70 cursor-pointer transition-colors hover:bg-bg-elev-1",
                  (checked || isPreview) && "bg-accent/10",
                )}
              >
                <td className="py-2 pl-2 pr-1 align-middle" onClick={(e) => e.stopPropagation()}>
                  <input
                    type="checkbox"
                    checked={checked}
                    onChange={() => onCheck(m)}
                    aria-label={checked ? `Deselect media #${m.id}` : `Select media #${m.id}`}
                    className="h-4 w-4 accent-accent cursor-pointer"
                  />
                </td>
                <td className="py-2 px-2 align-middle">
                  <div className="relative w-10 h-10 rounded overflow-hidden bg-bg-elev-1 border border-border shrink-0">
                    {thumb.src ? (
                      // eslint-disable-next-line @next/next/no-img-element
                      <img
                        src={thumb.src}
                        alt=""
                        aria-hidden
                        loading="lazy"
                        decoding="async"
                        onError={thumb.onError}
                        className="w-full h-full object-cover"
                      />
                    ) : (
                      <div className="w-full h-full grid place-items-center text-[10px] text-fg-dim">{m.type}</div>
                    )}
                  </div>
                </td>
                <td className="py-2 px-2 align-middle max-w-[260px]">
                  <div className="truncate font-medium text-fg" title={title}>{title}</div>
                  <div className="text-xs text-fg-dim truncate">
                    #{m.id}{date ? ` · ${date}` : ""}
                  </div>
                </td>
                <td className="py-2 px-2 align-middle whitespace-nowrap text-xs text-fg-dim">
                  <span className="capitalize text-fg">{m.type}</span>
                  {dur ? ` · ${dur}` : ""}
                </td>
                <td className="py-2 px-2 align-middle max-w-[200px]">
                  {tags.length > 0 ? (
                    <div className="flex flex-wrap gap-1">
                      {tags.slice(0, 3).map((tag) => (
                        <span
                          key={tag}
                          className="px-1.5 py-0.5 rounded bg-bg-elev-1 border border-border text-[11px] text-fg-dim truncate max-w-[90px]"
                        >
                          {tag}
                        </span>
                      ))}
                      {tags.length > 3 && (
                        <span className="text-[11px] text-fg-dim">+{tags.length - 3}</span>
                      )}
                    </div>
                  ) : (
                    <span className="text-xs text-fg-dim">—</span>
                  )}
                </td>
                <td className="py-2 px-2 align-middle whitespace-nowrap text-xs text-fg-dim">
                  {itemPriceStats(m)}
                </td>
                <td className="py-2 pl-2 pr-2 align-middle text-right whitespace-nowrap" onClick={(e) => e.stopPropagation()}>
                  <div className="inline-flex items-center gap-1">
                    {isVideo && (
                      <button
                        type="button"
                        aria-label={`Play media #${m.id}`}
                        title="Preview video"
                        onClick={() => onPlay(m)}
                        className="p-1.5 rounded text-fg-dim hover:text-fg hover:bg-bg-elev-2"
                      >
                        <Play size={14} aria-hidden />
                      </button>
                    )}
                    <button
                      type="button"
                      aria-label={`Details for media #${m.id}`}
                      title="Media details"
                      onClick={() => onSelect(m)}
                      className="p-1.5 rounded text-fg-dim hover:text-fg hover:bg-bg-elev-2"
                    >
                      <Eye size={14} aria-hidden />
                    </button>
                  </div>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

"use client";


import { Fragment, useEffect, useState } from "react";

import { cn } from "@/lib/utils";
import { enqueueIdleChunks } from "@/lib/idlePreload";
import { lazyModule, preloadQuietly, useLazyModule } from "@/lib/lazyModule";
import { MP } from "@/lib/messagesPro";
import { type VaultMedia } from "@/lib/relay";
import { proxyMediaThumb } from "@/lib/mediaUrl";
import { blurGroupClass, useBlurMode } from "@/hooks/useBlurMode";
import { uploadErrorText, type useComposerUploads } from "@/hooks/useComposerUploads";
import type { FanVaultEntry } from "@/hooks/useFanVaultHistory";
import type { UseReorderResult } from "@/hooks/useReorder";
import { isDrmOnlyVideo, progressiveVideoSrc, videoPosterFrames } from "@/lib/vaultVideoSrc";

import { canBeFreePreview, type composerView } from "./composerDraft";
import type { PickedGif } from "./GifPicker";

const ppvTilePreviewMod = lazyModule(() => import("./PpvTilePreview"));

export interface PpvTilesProps {
  attached: VaultMedia[];
  view: Pick<ReturnType<typeof composerView>, "previews" | "paid" | "priceLabel" | "showDivider">;
  uploads: Pick<ReturnType<typeof useComposerUploads>, "chips" | "retry" | "remove">;
  accountId: string | null;
  disabled?: boolean;
  reorder: UseReorderResult;
  byMedia?: Record<string, FanVaultEntry>;
  onRemove: (id: number) => void;
  gifs: PickedGif[];
  onRemoveGif: (id: string) => void;
}

export function PpvTiles({
  attached, view, uploads, accountId, disabled, reorder, byMedia, onRemove, gifs, onRemoveGif,
}: PpvTilesProps) {
  const { previews, paid, priceLabel, showDivider } = view;
  const [blurMode] = useBlurMode();
  const blurCls = blurGroupClass(blurMode);
  const [enlarged, setEnlarged] = useState<VaultMedia | null>(null);
  const previewUi = useLazyModule(ppvTilePreviewMod, enlarged != null);
  const hasAttached = attached.length > 0;
  useEffect(() => {
    if (!hasAttached) return;
    return enqueueIdleChunks([ppvTilePreviewMod], 3);
  }, [hasAttached]);
  const preloadPreview = () => preloadQuietly(ppvTilePreviewMod);
  return (
    <>
      {attached.map((m, idx) => {
        // A just-uploaded file has no CDN thumb yet: show its blob preview.
        const thumb = m._localPreview || proxyMediaThumb(m, accountId, m.id, 80, "cover");
        // A still-uploading `_claim` can't be named in `previews`, so OF locks it: render PPV, not FREE.
        const isFreeTile = idx < previews && canBeFreePreview(m);
        const isDragging = reorder.draggingIndex === idx;
        const isDragOver = reorder.dragOverIndex === idx && !isDragging;
        // BOUGHT wins over the PPV split: warn before re-sending an item this fan already paid for.
        const fanEntry = byMedia?.[String(m.id)];
        const enlargeable = canEnlarge(m, accountId);
        const wasBought = fanEntry?.was_purchased === true;
        return (
          <Fragment key={m.id}>
            {showDivider && idx === previews && (
              <div
                className={cn(MP.ours.Composer.divider, "flex flex-col items-center justify-center uppercase select-none border-dashed border-fg-dim/60")}
                title="Items left of this line are free previews; items right are PPV-locked"
                aria-hidden
              >
                <span className="text-fg-dim leading-none">free ↑</span>
                <span className="text-muted leading-none">/</span>
                <span className="text-err leading-none">paid ↓</span>
              </div>
            )}
            <div
              draggable={!disabled}
              onDragStart={(e) => reorder.onDragStart(e, idx)}
              onDragOver={(e) => reorder.onDragOver(e, idx)}
              onDrop={(e) => reorder.onDrop(e, idx)}
              onDragEnd={reorder.onDragEnd}
              tabIndex={0}
              role={enlargeable ? "button" : "group"}
              aria-label={enlargeable ? `Preview attachment ${idx + 1}` : `Attachment ${idx + 1}`}
              title={enlargeable ? "Click to enlarge" : undefined}
              onPointerEnter={enlargeable ? preloadPreview : undefined}
              onPointerDown={enlargeable ? preloadPreview : undefined}
              onFocus={enlargeable ? preloadPreview : undefined}
              onClick={enlargeable ? () => setEnlarged(m) : undefined}
              onKeyDown={(e) => {
                if (e.target !== e.currentTarget) return;
                if (enlargeable && (e.key === "Enter" || e.key === " ")) {
                  e.preventDefault();
                  setEnlarged(m);
                } else if (e.key === "ArrowLeft") {
                  e.preventDefault();
                  reorder.onKeyboardMove(idx, -1);
                } else if (e.key === "ArrowRight") {
                  e.preventDefault();
                  reorder.onKeyboardMove(idx, 1);
                }
              }}
              className={cn(
                MP.ppvRow.attachment,
                MP.ours.Composer.tile,
                "relative overflow-hidden bg-bg-elev-1 group select-none",
                "motion-safe:transition-transform motion-safe:duration-150",
                "cursor-grab active:cursor-grabbing",
                "focus:outline-none focus:ring-2 focus:ring-accent",
                isDragging ? "opacity-40 border-accent" : "border-border",
                isDragOver && "ring-2 ring-accent",
              )}
            >
              {thumb ? (
                <img src={thumb} alt="" loading="lazy" decoding="async" draggable={false} className={cn("w-full h-full object-cover pointer-events-none", blurCls)} />
              ) : (
                <div className={cn(MP.ours.Composer.tileType, "w-full h-full grid place-items-center text-fg-dim")}>
                  {m.type === "audio" ? "🎤 audio" : m.type}
                </div>
              )}
              {(paid != null || wasBought) && (
                <div
                  className={cn(
                    MP.ours.Composer.tileBadge,
                    "absolute text-white shadow",
                    wasBought
                      ? "bg-ok"
                      : isFreeTile ? "bg-[var(--inf-offline,var(--color-fg-dim))]" : "bg-err",
                  )}
                  title={
                    wasBought
                      ? "BOUGHT — this fan has already purchased this item"
                      : isFreeTile
                        ? "Free preview — fans see this before paying"
                        : "PPV-locked — fans see this after paying"
                  }
                >
                  {wasBought ? "BOUGHT" : isFreeTile ? "FREE" : priceLabel || "PPV"}
                </div>
              )}
              <button
                type="button"
                onClick={(e) => { e.stopPropagation(); onRemove(m.id); }}
                className={cn(MP.ppvRow.attachmentRemove, MP.ours.Composer.tileRemove, "absolute bg-black/75 text-white")}
                aria-label="Remove attachment"
                title="Remove attachment"
              >
                ✕
              </button>
            </div>
          </Fragment>
        );
      })}
      {uploads.chips.map((u) => (
        <div
          key={u.key}
          role="group"
          aria-label={u.status === "failed" ? `Upload failed: ${u.file.name}` : `Uploading ${u.file.name}`}
          title={u.status === "failed" ? `${u.file.name}: ${u.error ?? ""}` : `Uploading ${u.file.name}…`}
          className={cn(
            MP.ppvRow.attachment,
            MP.ours.Composer.tile,
            "relative overflow-hidden bg-bg-elev-1 group",
            u.status === "failed" ? cn(MP.ours.Composer.uploadFailed, "w-auto flex items-center border-err/50 text-err") : "border-border",
          )}
        >
          {u.status === "uploading" ? (
            <>
              {u.previewUrl && u.file.type.startsWith("image/") && (
                // eslint-disable-next-line @next/next/no-img-element
                <img src={u.previewUrl} alt="" className={cn("w-full h-full object-cover opacity-50", blurCls)} />
              )}
              <span role="status" aria-label="Uploading" className="absolute inset-0 grid place-items-center">
                <span aria-hidden className="size-4 rounded-full border-2 border-fg-dim/40 border-t-accent motion-safe:animate-spin" />
              </span>
            </>
          ) : (
            <>
              <span className="truncate min-w-0">⚠ {uploadErrorText(u.error ?? "")}</span>
              <button
                type="button"
                onClick={() => uploads.retry(u.key)}
                className="shrink-0 underline hover:text-fg"
              >
                Retry
              </button>
            </>
          )}
          <button
            type="button"
            onClick={() => uploads.remove(u.key)}
            className={cn(MP.ppvRow.attachmentRemove, MP.ours.Composer.tileRemove, "absolute bg-black/75 text-white")}
            aria-label="Remove upload"
            title="Remove upload"
          >
            ✕
          </button>
        </div>
      ))}
      {gifs.map((g) => (
        <div
          key={g.id}
          title={gifs.length > 1 ? `${gifs.length} GIFs — sent as separate messages` : "1 GIF attached"}
          className={cn(MP.ppvRow.attachment, MP.ours.Composer.tile, "relative overflow-hidden border-border bg-bg-elev-1")}
        >
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={g.thumbUrl} alt={g.title || "GIF"} className="w-full h-full object-cover" />
          <button
            type="button"
            onClick={() => onRemoveGif(g.id)}
            className={cn(MP.ppvRow.attachmentRemove, MP.ours.Composer.tileRemove, "absolute bg-black/75 text-white")}
            aria-label="Remove GIF"
            title="Remove GIF"
          >
            ✕
          </button>
        </div>
      ))}
      {enlarged && previewUi && (
        <previewUi.PpvTilePreview media={enlarged} accountId={accountId} onClose={() => setEnlarged(null)} />
      )}
    </>
  );
}

function canEnlarge(m: VaultMedia, accountId: string | null): boolean {
  if (m.type === "video") return !!progressiveVideoSrc(m) || (isDrmOnlyVideo(m) && videoPosterFrames(m).length > 0);
  return m.type !== "audio" && (!!m._localPreview || (m.id > 0 && !!accountId));
}

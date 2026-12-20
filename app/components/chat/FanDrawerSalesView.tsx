"use client";


import { useRef, useState } from "react";
import { CircleDollarSign, Lock } from "lucide-react";

import { useModalFocus } from "@/components/ui/ifModal";
import { useBodyScrollLock } from "@/hooks/useBodyScrollLock";

import { blurGroupClass, blurImageClass, useBlurMode } from "@/hooks/useBlurMode";
import { HOVER_DELAY_MS, scrubCountdownSec, SCRUB_FRAMES, useHoverPreview } from "@/hooks/useHoverPreview";
import { money } from "@/lib/format";
import { proxyImage, proxyScrubFrame, thumbWidth } from "@/lib/mediaUrl";
import { MP } from "@/lib/messagesPro";
import { cn, fmtRelTime } from "@/lib/utils";
import {
  fmtSaleCardDate, formatAccounting, PPV_PILL_BG, ppvDraft,
  type LightboxMedia, type PpvPoint, type PpvSaleThumb,
} from "./fanDrawerSales";
import { PricePill } from "./FanDrawerUnsoldSection";
import { type PickedTemplate } from "./pickedTemplate";

const INITIAL_SALE_ROWS = 3;
const SALE_THUMB_PX = 120;

export function PpvSalesSection({
  points, currency, accountId,
  fetching, updatedAt, canLoadMore, loadMoreFailed, loadingMore, onLoadMore, onRefresh, onOpenMedia, onComposeWith,
}: {
  points: PpvPoint[];
  currency: string | null;
  accountId: string;
  fetching: boolean;
  updatedAt: number;
  canLoadMore: boolean;
  loadMoreFailed?: boolean;
  loadingMore: boolean;
  onLoadMore: () => void;
  onRefresh?: () => void;
  onOpenMedia: (m: LightboxMedia) => void;
  onComposeWith?: (t: PickedTemplate) => void;
}) {
  const rows = [...points].reverse();
  const [showAll, setShowAll] = useState(false);
  const [expandedKeys, setExpandedKeys] = useState<Set<string>>(() => new Set());

  const toggleExpanded = (key: string) => {
    setExpandedKeys((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key); else next.add(key);
      return next;
    });
  };

  const visibleRows = showAll ? rows : rows.slice(0, INITIAL_SALE_ROWS);
  const hiddenCount = rows.length - visibleRows.length;
  if (!rows.length && !canLoadMore) return null;

  return (
    <div className="space-y-2 mt-3">
      {rows.length > 0 && (updatedAt > 0 || onRefresh) && <div className="flex items-center justify-end gap-2">
        {updatedAt > 0 && (
          <span className={cn(MP.ours.FanDrawer.mediaStamp, "text-fg-dim")} title={new Date(updatedAt).toLocaleString()}>
            {fmtRelTime(new Date(updatedAt).toISOString())}
          </span>
        )}
        {onRefresh && (
          <button
            type="button"
            onClick={onRefresh}
            disabled={fetching}
            title="Refresh OnlyFans gallery now (otherwise auto-refreshes after 30 min)"
            aria-label="Refresh gallery"
            className={cn(
              MP.ours.FanDrawer.mediaRefresh,
              "grid md:block place-items-center text-fg-dim hover:text-fg disabled:opacity-50",
              fetching && "animate-spin",
            )}
          >
            ↻
          </button>
        )}
      </div>}
      {rows.length > 0 && (
        <div className="space-y-2">
          {visibleRows.map((row) => (
            <PpvSaleRow
              key={row.key}
              row={row}
              currency={currency}
              accountId={accountId}
              expanded={expandedKeys.has(row.key)}
              onToggle={() => toggleExpanded(row.key)}
              onOpenMedia={onOpenMedia}
              onComposeWith={onComposeWith}
            />
          ))}
          {hiddenCount > 0 && !showAll && (
            <button
              type="button"
              onClick={() => setShowAll(true)}
              className={cn(MP.ours.FanDrawer.showMore, "w-full text-fg-dim hover:text-fg border-dashed border-border")}
            >
              Show {hiddenCount} more
            </button>
          )}
          {showAll && rows.length > INITIAL_SALE_ROWS && (
            <button
              type="button"
              onClick={() => setShowAll(false)}
              className={cn(MP.ours.FanDrawer.showMore, "w-full text-fg-dim hover:text-fg border-dashed border-border")}
            >
              Show less
            </button>
          )}
        </div>
      )}
      {canLoadMore && (
        <button
          type="button"
          onClick={onLoadMore}
          disabled={loadingMore}
          className={cn(MP.ours.FanDrawer.loadMore, "w-full text-[var(--inf-accent-text,var(--color-accent))] border-dashed border-accent/50 disabled:opacity-50 disabled:cursor-progress")}
        >
          {loadingMore ? "Loading…" : loadMoreFailed ? "Retry" : "Load more from server"}
        </button>
      )}
    </div>
  );
}

function PpvSaleRow({
  row, currency, accountId, expanded, onToggle, onOpenMedia, onComposeWith,
}: {
  row: PpvPoint;
  currency: string | null;
  accountId: string;
  expanded: boolean;
  onToggle: () => void;
  onOpenMedia: (m: LightboxMedia) => void;
  onComposeWith?: (t: PickedTemplate) => void;
}) {
  const accounting = formatAccounting(row, currency);
  const [blurMode] = useBlurMode();
  const PillIcon = row.bought ? CircleDollarSign : Lock;
  const item = row.item;
  return (
    <article className={MP.ours.FanDrawer.saleItem}>
      <div className={cn(MP.ours.FanDrawer.saleHead, "flex items-center")}>
        <span className={cn(
          MP.ours.FanDrawer.pricePill, "inline-flex items-center text-white",
          row.bought ? PPV_PILL_BG.bought : PPV_PILL_BG.locked,
        )}>
          <PillIcon aria-hidden className={MP.ours.FanDrawer.pillIcon} />
          <span className="sr-only">{row.bought ? "Bought" : "Locked"}</span>
          <span><PricePill cents={row.priceCents} currency={currency} exact /></span>
        </span>
        <span className={cn(MP.ours.FanDrawer.rowDate, "text-fg-dim flex-1 min-w-0 truncate")}>
          {fmtSaleCardDate(row.purchasedAt ?? row.at)}
        </span>
      </div>
      <div className={cn(MP.ours.FanDrawer.saleCard, "bg-[var(--inf-card,var(--color-bg-elev-1))] border-[var(--inf-card-border,var(--color-border))] overflow-hidden")}>
        {row.thumbs.length > 0 && (
          <div className={MP.ours.FanDrawer.saleGrid}>
            {row.thumbs.map((t, i) => {
              const openInLightbox = () => {
                if (!t.rawFullUrl && !t.rawUrl && !t.rawVideoUrl) return;
                onOpenMedia({
                  proxiedUrl: proxyImage(
                    t.isVideo ? (t.rawVideoUrl || t.rawFullUrl || t.rawUrl)
                              : (t.rawFullUrl || t.rawUrl),
                    accountId,
                  ),
                  isVideo: t.isVideo,
                });
              };
              return (
                <div key={i} className="relative">
                  {t.isVideo && t.rawVideoUrl ? (
                    <VideoScrubThumb thumb={t} accountId={accountId} onClick={openInLightbox} />
                  ) : (
                    <button
                      type="button"
                      onClick={(e) => { e.stopPropagation(); openInLightbox(); }}
                      className={cn(MP.ours.FanDrawer.saleThumb, "relative block bg-bg-elev-2 border-border overflow-hidden group")}
                      title="Click to preview"
                    >
                      {t.rawUrl ? (
                        <img
                          src={proxyImage(t.rawUrl, accountId, null, thumbWidth(SALE_THUMB_PX), "cover")}
                          alt=""
                          loading="lazy"
                          decoding="async"
                          className={cn(
                            "w-full h-full object-cover transition-transform group-hover:scale-105",
                            blurImageClass(blurMode),
                            blurMode === "hover" && "transition-[transform,translate,scale,rotate,filter]",
                          )}
                        />
                      ) : (
                        <div className={cn(MP.ours.FanDrawer.thumbEmpty, "w-full h-full grid place-items-center text-fg-dim")}>—</div>
                      )}
                      {t.isVideo && (
                        <span className="absolute inset-0 grid place-items-center bg-black/20 text-white text-lg pointer-events-none">
                          ▶
                        </span>
                      )}
                    </button>
                  )}
                  {!row.bought && (
                    <span aria-label="Locked media" className={cn(MP.ours.FanDrawer.thumbLock, "absolute grid place-items-center bg-black/60 text-white pointer-events-none")}>
                      <Lock aria-hidden className={MP.ours.FanDrawer.pillIcon} />
                    </span>
                  )}
                </div>
              );
            })}
          </div>
        )}

        {expanded && (
          <div className={MP.ours.FanDrawer.saleBody}>
            {row.text ? (
              <div className="text-fg whitespace-pre-wrap break-words">{row.text}</div>
            ) : row.thumbs.length > 0 ? (
              null
            ) : (
              <div className="text-fg-dim italic">
                No matching OnlyFans gallery item — try Load more, or the
                original message may have been deleted.
              </div>
            )}
            {(accounting || row.employeeName) && (
              <div className={cn(MP.ours.FanDrawer.saleAccounting, "text-fg-dim flex flex-wrap border-border/60")}>
                {accounting && <span>{accounting}</span>}
                {row.employeeName && (
                  <span style={row.employeeColor ? { color: row.employeeColor } : undefined}>
                    · {row.employeeName}
                  </span>
                )}
              </div>
            )}
          </div>
        )}

        <div className={cn(MP.ours.FanDrawer.saleFoot, "flex items-center justify-between")}>
          <button
            type="button"
            onClick={onToggle}
            aria-expanded={expanded}
            className={cn(MP.ours.FanDrawer.readMore, "text-[var(--inf-accent-text,var(--color-accent))] hover:underline")}
          >
            Read more
          </button>
          {onComposeWith && item && (
            <button
              type="button"
              onClick={() => onComposeWith(ppvDraft(item))}
              className={cn(MP.ours.FanDrawer.copyDraft, "bg-bg-elev-2 hover:bg-bg-elev-2/70 text-fg")}
              title="Load this PPV into the composer"
            >
              Copy as draft
            </button>
          )}
        </div>
      </div>
    </article>
  );
}

export function VideoScrubThumb({
  thumb, accountId, onClick,
}: {
  thumb: PpvSaleThumb;
  accountId: string;
  onClick: () => void;
}) {
  const hover = useHoverPreview(HOVER_DELAY_MS);
  const [blurMode] = useBlurMode();
  const blurCls = blurGroupClass(blurMode);
  const { sid, frame } = hover.state;
  const hovered = hover.state.id !== null;
  const frameReady = hover.state.scrub === "ready";
  const countdownSec = scrubCountdownSec(hover.state);
  const [canHover] = useState(
    () =>
      typeof window !== "undefined" &&
      // Touch synthesises mouseenter on tap, which would start a 12-frame ffmpeg storyboard build.
      window.matchMedia("(hover: hover) and (pointer: fine)").matches,
  );

  return (
    <button
      type="button"
      onClick={(e) => { e.stopPropagation(); onClick(); }}
      onMouseEnter={canHover ? () => hover.start(0, thumb.durationSec, thumb.rawVideoUrl, accountId) : undefined}
      onMouseLeave={canHover ? () => hover.stop() : undefined}
      className={cn(MP.ours.FanDrawer.saleThumb, "relative block bg-bg-elev-2 border-border overflow-hidden group")}
      title={canHover ? "Hover to scrub, click to play" : "Tap to play"}
    >
      {thumb.rawUrl ? (
        <img
          src={proxyImage(thumb.rawUrl, accountId, null, thumbWidth(SALE_THUMB_PX), "cover")}
          alt=""
          loading="lazy"
          decoding="async"
          className={cn("absolute inset-0 w-full h-full object-cover", blurCls)}
        />
      ) : (
        <div className={cn(MP.ours.FanDrawer.scrubEmpty, "absolute grid place-items-center text-fg-dim")}>—</div>
      )}
      {hovered && sid &&
        Array.from({ length: SCRUB_FRAMES }).map((_, idx) => (
          <img
            key={`${sid}-${idx}`}
            src={proxyScrubFrame(
              thumb.rawVideoUrl,
              accountId,
              idx,
              thumb.durationSec,
              sid,
            )}
            alt=""
            aria-hidden={idx !== frame}
            decoding="async"
            {...hover.frameProps(idx)}
            style={{
              opacity: idx === frame && frameReady ? 1 : 0,
            }}
            className={cn(
              "absolute inset-0 w-full h-full object-cover transition-opacity duration-200",
              blurCls,
              blurMode === "hover" && "transition-[opacity,filter]",
            )}
          />
        ))}
      {hovered && hover.state.scrub === "loading" && (
        <>
          <div aria-hidden className="scrub-shimmer pointer-events-none" />
          <div
            aria-hidden
            className="absolute inset-0 grid place-items-center pointer-events-none"
          >
            <span className={cn(MP.ours.FanDrawer.countdown, "text-white/85 drop-shadow-black/70")}>
              {countdownSec > 0 ? `${Math.ceil(countdownSec)}s` : "…"}
            </span>
          </div>
        </>
      )}
      {!hovered && (
        <span className="absolute inset-0 grid place-items-center bg-black/20 text-white text-lg pointer-events-none">
          ▶
        </span>
      )}
    </button>
  );
}

export function MediaLightbox({ media, onClose }: { media: LightboxMedia; onClose: () => void }) {
  const [blurMode] = useBlurMode();
  const boxRef = useRef<HTMLDivElement>(null);
  useModalFocus(boxRef, onClose);
  useBodyScrollLock();
  const mediaClass = cn("max-w-full max-h-full rounded-md", blurImageClass(blurMode === "constant" ? blurMode : "off"));
  return (
    <div
      ref={boxRef}
      role="dialog"
      aria-modal="true"
      aria-label="Media"
      tabIndex={-1}
      className="fixed inset-0 z-50 bg-black/80 flex items-center justify-center p-4 outline-none"
      onClick={onClose}
    >
      {media.isVideo ? (
        <video
          src={media.proxiedUrl}
          controls
          autoPlay
          playsInline
          className={mediaClass}
          onClick={(e) => e.stopPropagation()}
        />
      ) : (
        <img
          src={media.proxiedUrl}
          alt=""
          className={mediaClass}
          onClick={(e) => e.stopPropagation()}
        />
      )}
      <button
        type="button"
        onClick={onClose}
        className={cn(MP.ours.FanDrawer.lightboxClose, "absolute text-white grid place-items-center bg-black/40 hover:bg-black/60")}
        aria-label="Close preview"
        title="Close preview"
      >
        ×
      </button>
    </div>
  );
}

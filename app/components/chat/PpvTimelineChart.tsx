"use client";


import { useLayoutEffect, useRef, useState } from "react";

import { blurImageClass, useBlurMode } from "@/hooks/useBlurMode";
import { fmtMoney, money } from "@/lib/format";
import { proxyImage } from "@/lib/mediaUrl";
import { MP } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";
import {
  chartGeometry, fmtChartDate, PPV_PER_PAGE, type LightboxMedia, type MediaCounts, type PpvPoint, type PpvStats,
} from "./fanDrawerSales";

const pct = (n: number) => `${n}%`;
const LABEL_ROOM = { full: 32, compact: 22 };
const OLDEST_EDGE_PX = 24;
const MIN_SLOT_PX = 60;
const MIN_PER_PAGE = 3;

function countsText(c: MediaCounts): string {
  return ([["Photo", c.photo], ["Video", c.video], ["Audio", c.audio], ["GIF", c.gif]] as const)
    .filter(([, n]) => n > 0).map(([k, n]) => `${k} ${n}`).join(" · ");
}

export function PpvTimelineChart({
  points, stats, currency, accountId, compact = false, loading, failed, onRetry, hasOlder, onOlder, onOpenMedia,
}: {
  points: PpvPoint[];
  stats: PpvStats;
  currency: string | null;
  accountId: string;
  compact?: boolean;
  loading: boolean;
  failed?: boolean;
  onRetry?: () => void;
  hasOlder?: boolean;
  onOlder?: () => void;
  onOpenMedia?: (m: LightboxMedia) => void;
}) {
  const [blurMode] = useBlurMode();
  const scroller = useRef<HTMLDivElement>(null);
  const fromRight = useRef(0);
  const drag = useRef<{ x: number; left: number } | null>(null);
  const [perPage, setPerPage] = useState(PPV_PER_PAGE);
  const empty = points.length === 0;
  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const fit = () => {
      if (el.clientWidth) setPerPage(Math.max(MIN_PER_PAGE, Math.min(PPV_PER_PAGE, Math.floor(el.clientWidth / MIN_SLOT_PX))));
    };
    fit();
    const ro = new ResizeObserver(fit);
    ro.observe(el);
    return () => ro.disconnect();
  }, [empty]);
  useLayoutEffect(() => {
    const el = scroller.current;
    if (el) el.scrollLeft = el.scrollWidth - el.clientWidth - fromRight.current;
  }, [points.length, perPage]);

  const status = cn(MP.ours.FanDrawer.status, "text-fg-dim");
  if (empty) {
    if (loading) return <div className={status}>Loading PPVs…</div>;
    if (failed) {
      return (
        <div className={status}>
          Couldn&apos;t load PPVs.{" "}
          {onRetry && <button type="button" onClick={onRetry} className="underline hover:text-fg">Retry</button>}
        </div>
      );
    }
    return <div className={status}>No PPVs sent yet.</div>;
  }

  const geo = chartGeometry(points, { perPage, padTop: compact ? LABEL_ROOM.compact : LABEL_ROOM.full });
  const windowHint = `Over the last ${stats.all} PPVs sent`;
  const plot = cn(compact ? MP.ours.FanDrawer.ppvChartPlotCompact : MP.ours.FanDrawer.ppvChartPlot, "relative");
  const onScroll = () => {
    const el = scroller.current;
    if (!el) return;
    fromRight.current = el.scrollWidth - el.clientWidth - el.scrollLeft;
    if (el.scrollLeft < OLDEST_EDGE_PX && hasOlder && !loading) onOlder?.();
  };

  return (
    <figure role="group" aria-label="PPV timeline" className="min-w-0">
      <figcaption className={cn(MP.ours.FanDrawer.ppvChartHead, "flex flex-wrap justify-end text-fg-dim")} title={windowHint}>
        <span>Max: <b className="text-fg">{money(stats.maxCents, currency)}</b></span>
        <span>Min: <b className="text-fg">{money(stats.minCents, currency)}</b></span>
      </figcaption>
      <div className="flex">
        <div aria-hidden className={cn(MP.ours.FanDrawer.ppvChartYAxis, "shrink-0 text-fg-dim")}>
          <div className={plot}>
            {geo.ticks.map((t) => (
              <span key={t.cents} style={{ top: pct(t.yPct) }} className={cn(MP.ours.FanDrawer.ppvChartTick, "absolute whitespace-nowrap")}>
                {money(t.cents, currency)}
              </span>
            ))}
          </div>
        </div>
        <div
          ref={scroller}
          data-testid="ppv-chart-scroll"
          onScroll={onScroll}
          onPointerDown={(e) => {
            if (e.pointerType !== "mouse" || !scroller.current) return;
            drag.current = { x: e.clientX, left: scroller.current.scrollLeft };
          }}
          onPointerMove={(e) => {
            if (drag.current && scroller.current) scroller.current.scrollLeft = drag.current.left - (e.clientX - drag.current.x);
          }}
          onPointerUp={() => { drag.current = null; }}
          onPointerLeave={() => { drag.current = null; }}
          className="min-w-0 flex-1 overflow-x-auto overscroll-x-contain cursor-grab active:cursor-grabbing select-none scrollbar-thin"
        >
          <div className="relative" style={{ width: pct(geo.widthPct) }}>
            <div className={plot}>
              {geo.ticks.map((t) => (
                <div key={t.cents} style={{ top: pct(t.yPct) }}
                     className={cn(MP.ours.FanDrawer.ppvChartGrid, "absolute border-[var(--inf-chart-grid,var(--color-border))]")} />
              ))}
              <svg aria-hidden viewBox="0 0 100 100" preserveAspectRatio="none" className="absolute inset-0 size-full overflow-visible">
                <path d={geo.path} fill="none" vectorEffect="non-scaling-stroke"
                      className="stroke-[var(--inf-glyph-stroke,var(--color-accent))] stroke-2" />
              </svg>
              {points.map((p, i) => {
                const at = geo.points[i];
                const thumb = p.thumbs[0];
                const price = fmtMoney(p.priceCents, currency ?? "USD");
                const tip = [`${p.bought ? "Bought" : "Locked"} ${price}`, countsText(p.counts), p.text].filter(Boolean).join("\n");
                return (
                  <div key={p.key} style={{ left: pct(at.xPct), top: pct(at.yPct) }} className="absolute" title={tip}>
                    <span className={cn(MP.ours.FanDrawer.ppvChartPoint, "absolute block bg-white border-[var(--inf-glyph-stroke,var(--color-accent))]")} />
                    <span className={cn(MP.ours.FanDrawer.ppvChartLabel, "absolute flex flex-col items-center")}>
                      {!compact && (
                        <button
                          type="button"
                          disabled={!thumb || !onOpenMedia}
                          onClick={() => thumb && onOpenMedia?.({
                            proxiedUrl: proxyImage(thumb.isVideo ? (thumb.rawVideoUrl || thumb.rawFullUrl) : (thumb.rawFullUrl || thumb.rawUrl), accountId),
                            isVideo: thumb.isVideo,
                          })}
                          aria-label={`Preview the ${price} PPV`}
                          className={cn(MP.ours.FanDrawer.ppvChartThumb, "relative block overflow-hidden bg-bg-elev-2 text-fg-dim grid place-items-center")}
                        >
                          {thumb?.rawUrl ? (
                            <img src={proxyImage(thumb.rawUrl, accountId)} alt="" loading="lazy" decoding="async" draggable={false}
                                 className={cn("absolute inset-0 w-full h-full object-cover", blurImageClass(blurMode))} />
                          ) : "—"}
                          {thumb?.isVideo && <span className="absolute inset-0 grid place-items-center bg-black/20 text-white pointer-events-none">▶</span>}
                        </button>
                      )}
                      <span className={cn(
                        MP.ours.FanDrawer.ppvChartPill, "whitespace-nowrap text-white",
                        p.bought ? "bg-[var(--inf-ppv-bought,var(--color-ok))]" : "bg-[var(--inf-ppv-locked,var(--color-err))]",
                      )}>
                        {price}
                      </span>
                    </span>
                  </div>
                );
              })}
            </div>
            <div aria-hidden className={cn(MP.ours.FanDrawer.ppvChartXAxis, "relative text-fg-dim")}>
              {points.map((p, i) => (
                <span key={p.key} style={{ left: pct(geo.points[i].xPct), width: pct(geo.slotPct) }}
                      className={cn(MP.ours.FanDrawer.ppvChartXLabel, "absolute text-center whitespace-nowrap")}>
                  {fmtChartDate(p.at)}
                </span>
              ))}
            </div>
          </div>
        </div>
      </div>
      <div className={cn(MP.ours.FanDrawer.ppvChartLegend, "flex justify-center text-fg-dim")}>
        <span className="inline-flex items-center gap-1">
          <span className={cn(MP.ours.FanDrawer.ppvChartSwatch, "inline-block bg-[var(--inf-ppv-bought,var(--color-ok))]")} />Bought
        </span>
        <span className="inline-flex items-center gap-1">
          <span className={cn(MP.ours.FanDrawer.ppvChartSwatch, "inline-block bg-[var(--inf-ppv-locked,var(--color-err))]")} />Locked
        </span>
      </div>
    </figure>
  );
}

"use client";


import { useLayoutEffect, useRef, useState } from "react";

import { blurImageClass, useBlurMode } from "@/hooks/useBlurMode";
import { fmtMoney, money } from "@/lib/format";
import { proxyImage } from "@/lib/mediaUrl";
import { MP } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";
import {
  chartGeometry, chartStatus, fmtChartDate, PPV_PER_PAGE, type LightboxMedia, type MediaCounts, type PpvPoint, type PriceRange,
} from "./fanDrawerSales";

const pct = (n: number) => `${n}%`;
const LABEL_ROOM = { full: 32, compact: 22 };
const STATUS_TEXT = {
  failed: "Couldn't load PPVs.",
  loading: "Loading PPVs…",
  olderOnly: "No PPVs loaded yet.",
  none: "No PPVs sent yet.",
};
const OLDEST_EDGE_PX = 24;
const MIN_SLOT_PX = 60;
const MIN_PER_PAGE = 3;

function countsText(c: MediaCounts): string {
  return ([["Photo", c.photo], ["Video", c.video], ["Audio", c.audio], ["GIF", c.gif]] as const)
    .filter(([, n]) => n > 0).map(([k, n]) => `${k} ${n}`).join(" · ");
}

export function PpvTimelineChart({
  points, priceRange, currency, priceRangeCurrency = currency, accountId, compact = false, loading, failed, onRetry, hasOlder, fetching, onOlder, onOpenMedia,
}: {
  points: PpvPoint[];
  priceRange: PriceRange | null;
  priceRangeCurrency?: string | null;
  currency: string | null;
  accountId: string;
  compact?: boolean;
  loading: boolean;
  failed: boolean;
  onRetry: () => void;
  hasOlder: boolean;
  fetching: boolean;
  onOlder: () => void;
  onOpenMedia: (m: LightboxMedia) => void;
}) {
  const [blurMode] = useBlurMode();
  const scroller = useRef<HTMLDivElement>(null);
  const fromRight = useRef(0);
  const drag = useRef<{ x: number; left: number } | null>(null);
  const moved = useRef(false);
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

  const status = chartStatus({ empty, loading, failed, hasOlder });
  const showRange = !empty || !!priceRange;
  const geo = chartGeometry(points, { perPage, padTop: compact ? LABEL_ROOM.compact : LABEL_ROOM.full });
  const plot = cn(compact ? MP.ours.FanDrawer.ppvChartPlotCompact : MP.ours.FanDrawer.ppvChartPlot, "relative");
  const onScroll = () => {
    const el = scroller.current;
    if (!el) return;
    fromRight.current = el.scrollWidth - el.clientWidth - el.scrollLeft;
  };

  return (
    <figure role="group" aria-label="PPV timeline" className="min-w-0">
      {(showRange || hasOlder) && (
        <figcaption className={cn(MP.ours.FanDrawer.ppvChartHead, "flex flex-wrap justify-end text-fg-dim")}>
          {showRange && <>
            <span>Max: <b className="text-fg">{money(priceRange?.max, priceRangeCurrency)}</b></span>
            <span>Min: <b className="text-fg">{money(priceRange?.min, priceRangeCurrency)}</b></span>
          </>}
          {hasOlder && (
            <button type="button" onClick={onOlder} disabled={fetching} className="underline disabled:opacity-50">Older</button>
          )}
        </figcaption>
      )}
      {status && (
        <div className={cn(MP.ours.FanDrawer.status, "text-fg-dim")}>
          {STATUS_TEXT[status]}
          {status === "failed" && <>{" "}
            <button type="button" onClick={onRetry} disabled={fetching} className="underline hover:text-fg">Retry</button>
          </>}
        </div>
      )}
      {!empty && <>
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
          tabIndex={0}
          aria-label="Scroll PPV timeline"
          onPointerDown={(e) => {
            moved.current = false;
            if (e.pointerType !== "mouse" || e.button !== 0 || !scroller.current) return;
            drag.current = { x: e.clientX, left: scroller.current.scrollLeft };
          }}
          onPointerMove={(e) => {
            if (!drag.current || !scroller.current) return;
            const delta = e.clientX - drag.current.x;
            if (Math.abs(delta) >= 5) moved.current = true;
            if (moved.current) scroller.current.scrollLeft = drag.current.left - delta;
          }}
          onPointerUp={(e) => {
            if (!drag.current) return;
            const delta = e.clientX - drag.current.x;
            drag.current = null;
            if (Math.abs(delta) >= 5) moved.current = true;
            if (delta >= 5 && (scroller.current?.scrollLeft ?? Infinity) < OLDEST_EDGE_PX
                && hasOlder && !fetching && !failed) onOlder();
          }}
          onPointerCancel={() => { drag.current = null; }}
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
                const price = currency ? fmtMoney(p.priceCents, currency) : "—";
                const tip = [`${p.bought ? "Bought" : "Locked"} ${price}`, countsText(p.counts), p.text].filter(Boolean).join("\n");
                return (
                  <div key={p.key} style={{ left: pct(at.xPct), top: pct(at.yPct) }} className="absolute" title={tip}>
                    <span className={cn(MP.ours.FanDrawer.ppvChartPoint, "absolute block bg-white border-[var(--inf-glyph-stroke,var(--color-accent))]")} />
                    <span className={cn(MP.ours.FanDrawer.ppvChartLabel, "absolute flex flex-col items-center")}>
                      {!compact && (
                        <button
                          type="button"
                          disabled={!thumb}
                          onClick={(e) => thumb && (!moved.current || e.detail === 0) && onOpenMedia({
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
                        <span className="sr-only">{p.bought ? "Bought" : "Locked"}, {fmtChartDate(p.at)}, </span>{price}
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
      </>}
    </figure>
  );
}

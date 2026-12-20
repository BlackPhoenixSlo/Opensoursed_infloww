"use client";


import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Image as ImageIcon, Music, Video } from "lucide-react";

import { blurImageClass, useBlurMode } from "@/hooks/useBlurMode";
import { POPUP_Z, useHydrated } from "@/hooks/usePopupDismiss";
import { fmtMoney, money } from "@/lib/format";
import { proxyImage, thumbWidth } from "@/lib/mediaUrl";
import { MP } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";
import {
  chartGeometry, chartStatus, fmtChartDate, PPV_PER_PAGE, PPV_PILL_BG, type LightboxMedia, type MediaCounts, type PpvPoint,
} from "./fanDrawerSales";
import { InfoIcon } from "./FanDrawerParts";

const pct = (n: number) => `${n}%`;
const LABEL_ROOM = 32;
const STATUS_TEXT = {
  failed: "Couldn't load PPVs.",
  loading: "Loading PPVs…",
  olderOnly: "No PPVs loaded yet.",
  none: "No PPVs sent yet.",
};
const MIN_SLOT_PX = 60;
const MIN_PER_PAGE = 3;
let lastPerPage = PPV_PER_PAGE;

const COUNT_KINDS = [["Photo", "photo", ImageIcon], ["Video", "video", Video], ["Audio", "audio", Music], ["GIF", "gif", ImageIcon]] as const;

function Counts({ counts }: { counts: MediaCounts }) {
  const shown = COUNT_KINDS.filter(([, k]) => counts[k] > 0);
  if (!shown.length) return null;
  return (
    <span className={cn(MP.ours.FanDrawer.ppvChartTipCounts, "flex flex-wrap")}>
      {shown.map(([label, k, Icon]) => (
        <span key={k} className={cn(MP.ours.FanDrawer.ppvChartTipCount, "inline-flex items-center")}>
          {label}<Icon aria-hidden className={MP.ours.FanDrawer.ppvChartTipIcon} />{counts[k]}
        </span>
      ))}
    </span>
  );
}

export function PpvTimelineChart({
  points, currency, accountId, loading, failed, onRetry, hasOlder, fetching, onOpenMedia,
}: {
  points: PpvPoint[];
  currency: string | null;
  accountId: string;
  loading: boolean;
  failed: boolean;
  onRetry: () => void;
  hasOlder: boolean;
  fetching: boolean;
  onOpenMedia: (m: LightboxMedia) => void;
}) {
  const [blurMode] = useBlurMode();
  const hydrated = useHydrated();
  const scroller = useRef<HTMLDivElement>(null);
  const tipRef = useRef<HTMLDivElement>(null);
  const fromRight = useRef(0);
  const drag = useRef<{ x: number; left: number } | null>(null);
  const moved = useRef(false);
  const [perPage, setPerPage] = useState(() => lastPerPage);
  const [tip, setTip] = useState<{ i: number; x: number; y: number; top: number } | null>(null);
  const [tipPos, setTipPos] = useState<{ left: number; top: number } | null>(null);
  const empty = points.length === 0;
  useEffect(() => {
    const el = scroller.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const fit = (w: number) => {
      if (w > 0) {
        const next = Math.max(MIN_PER_PAGE, Math.min(PPV_PER_PAGE, Math.floor(w / MIN_SLOT_PX)));
        lastPerPage = next;
        setPerPage(next);
      }
    };
    const ro = new ResizeObserver((entries) => {
      const w = entries[0]?.contentRect?.width ?? 0;
      fit(w > 0 ? w : el.clientWidth);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [empty]);
  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el || points.length <= perPage) return;
    const maxLeft = el.scrollWidth - el.clientWidth;
    if (maxLeft > 0) el.scrollLeft = Math.max(0, maxLeft - fromRight.current);
  }, [points.length, perPage]);

  useLayoutEffect(() => {
    if (!tip) {
      setTipPos(null);
      return;
    }
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const rect = tipRef.current?.getBoundingClientRect();
    const w = rect && rect.width > 0 ? rect.width : 200;
    const h = rect && rect.height > 0 ? rect.height : 48;
    const half = w / 2;
    const left = w >= vw - 16 ? vw / 2 : Math.max(8 + half, Math.min(tip.x, vw - 8 - half));
    const fitsBelow = tip.y + h + 12 <= vh - 8;
    const top = fitsBelow
      ? Math.max(8, Math.min(tip.y, vh - h - 8))
      : Math.max(8, tip.top - h - 12);
    setTipPos((prev) => (prev && prev.left === left && prev.top === top ? prev : { left, top }));
  }, [tip]);

  const status = chartStatus({ empty, loading, failed, hasOlder });
  const prices = points.map((p) => p.priceCents);
  const geo = chartGeometry(points, { perPage, padTop: LABEL_ROOM });
  const plot = cn(MP.ours.FanDrawer.ppvChartPlot, "relative");
  const onScroll = () => {
    const el = scroller.current;
    if (!el) return;
    fromRight.current = el.scrollWidth - el.clientWidth - el.scrollLeft;
    setTip(null);
  };
  const tipPoint = tip ? points[tip.i] : undefined;

  return (
    <figure role="group" aria-label="PPV timeline" className="min-w-0">
      <figcaption className={cn(MP.ours.FanDrawer.ppvChartHead, "flex flex-wrap items-center text-fg-dim")}>
        <span className={cn(MP.ours.FanDrawer.ppvChartTitle, "flex items-center text-fg")}>
          <InfoIcon title="Every PPV sent to this fan in the loaded Sales list, bought and locked" />PPV timeline
        </span>
        {!empty && <>
          <span className="ml-auto">Max: <b className="text-warn">{money(Math.max(...prices), currency)}</b></span>
          <span>Min: <b className="text-warn">{money(Math.min(...prices), currency)}</b></span>
        </>}
      </figcaption>
      {status && (
        <div className={cn(MP.ours.FanDrawer.status, "text-fg-dim")}>
          {STATUS_TEXT[status]}
          {status === "failed" && <>{" "}
            <button type="button" onClick={onRetry} disabled={fetching} className="underline hover:text-fg">Retry</button>
          </>}
        </div>
      )}
      {!empty && <div className={cn(MP.ours.FanDrawer.ppvChartCard, "bg-[var(--inf-card,var(--color-bg-elev-1))]")}>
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
            if (Math.abs(e.clientX - drag.current.x) >= 5) moved.current = true;
            drag.current = null;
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
                const show = (el: HTMLElement) => {
                  const r = el.getBoundingClientRect();
                  setTip({ i, x: r.left + r.width / 2, y: r.bottom, top: r.top });
                };
                const hide = () => setTip((t) => (t?.i === i ? null : t));
                return (
                  <div key={p.key} style={{ left: pct(at.xPct), top: pct(at.yPct) }} className="absolute"
                       onMouseEnter={(e) => show(e.currentTarget)} onMouseLeave={hide}
                       onFocus={(e) => show(e.currentTarget)} onBlur={hide}>
                    <span className={cn(MP.ours.FanDrawer.ppvChartPoint, "absolute block bg-white border-[var(--inf-glyph-stroke,var(--color-accent))]")} />
                    <span className={cn(MP.ours.FanDrawer.ppvChartLabel, "absolute flex flex-col items-center")}>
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
                          <img src={proxyImage(thumb.rawUrl, accountId, null, thumbWidth(48), "cover")} alt="" loading="lazy" decoding="async" draggable={false}
                               className={cn("absolute inset-0 w-full h-full object-cover", blurImageClass(blurMode))} />
                        ) : "if"}
                        {thumb?.isVideo && <span className="absolute inset-0 grid place-items-center bg-black/20 text-white pointer-events-none">▶</span>}
                      </button>
                      <span className={cn(
                        MP.ours.FanDrawer.ppvChartPill, "whitespace-nowrap text-white", p.bought ? PPV_PILL_BG.bought : PPV_PILL_BG.locked,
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
      <ul aria-label="Legend" className={cn(MP.ours.FanDrawer.ppvChartLegend, "flex justify-center text-fg-dim")}>
        {([["Bought", PPV_PILL_BG.bought], ["Locked", PPV_PILL_BG.locked]] as const).map(([label, swatch]) => (
          <li key={label} className={cn(MP.ours.FanDrawer.ppvChartChip, "flex items-center")}>
            <span aria-hidden className={cn(MP.ours.FanDrawer.ppvChartSwatch, swatch)} />{label}
          </li>
        ))}
      </ul>
      </div>}
      {tip && tipPoint && hydrated && createPortal(
        <div
          ref={tipRef}
          role="tooltip"
          style={{ left: tipPos?.left ?? tip.x, top: tipPos?.top ?? tip.y }}
          className={cn(MP.ours.FanDrawer.ppvChartTip, "pointer-events-none fixed flex flex-col border-border bg-panel text-fg shadow-lg", POPUP_Z)}
        >
          <Counts counts={tipPoint.counts} />
          {tipPoint.text && <span className="line-clamp-2 break-words">{tipPoint.text}</span>}
        </div>,
        document.body,
      )}
    </figure>
  );
}

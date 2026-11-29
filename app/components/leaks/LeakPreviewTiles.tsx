"use client";

import { useEffect, useReducer, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, Eye, EyeOff, Pause, Play } from "lucide-react";

import { IfButton, IfCard } from "@/components/ui/infloww";
import { useSfw } from "@/hooks/useBlurMode";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import { cn } from "@/lib/utils";

import { driftStep, googleReducer, googleStart, isRevealed, stripLine, type Drift } from "./leakGoogle";
import { leakKeys } from "./leakKeys";
import { LEAK_KIND_ICON, Pill } from "./LeakList";
import { classify, setVerdict, subscribeVerdicts, verdictOf, verdictSnapshot, type Verdict } from "./leakPerson";
import {
  createThumbQueue, PREVIEW_FAILED, RETRY_MS, stripTiles, thumbSrc, TILE_START, tileReducer, tileView, type Tile, type TileView,
} from "./leakPreview";
import { pageStatus, STALE_COPY } from "./leakTable";
import { leakRead } from "./leakRead";
import { viewerZone, type LeakPage, type LeakPill } from "./leakView";

export function useGoogleState(query: string, sfwOn: boolean) {
  const [state, dispatch] = useReducer(googleReducer, query, googleStart);
  const [seenSfw, setSeenSfw] = useState(sfwOn);
  if (seenSfw !== sfwOn) {
    setSeenSfw(sfwOn);
    dispatch({ type: "hide" });
  }
  return [state, dispatch] as const;
}

const queueThumb = createThumbQueue(4);

function useThumbSlot(attempt: 0 | 1 | null) {
  const [slot, setSlot] = useState<{ attempt: 0 | 1; release: () => void } | null>(null);
  useEffect(() => {
    if (attempt === null) return;
    const cancel = queueThumb((release) => setSlot({ attempt, release }));
    return () => {
      cancel();
      setSlot(null);
    };
  }, [attempt]);

  const admitted = slot !== null && slot.attempt === attempt;
  return { admitted, release: admitted ? slot.release : undefined };
}

export const useVerdicts = () => verdictOf(useSyncExternalStore(subscribeVerdicts, verdictSnapshot, verdictSnapshot));

function useVerdict(key: string | null): Verdict {
  const read = () => (key ? verdictSnapshot().get(key) ?? "unknown" : "person");
  return useSyncExternalStore(subscribeVerdicts, read, read);
}

export function useThumb(tile: Pick<Tile, "thumb">, sfwOn: boolean, revealed: boolean, personKey: string | null = null) {
  const [state, dispatch] = useReducer(tileReducer, TILE_START);
  const verdict = useVerdict(personKey);
  const waiting = state.phase === "waiting";
  useEffect(() => {
    if (!waiting) return;
    const t = setTimeout(() => dispatch({ type: "retry" }), RETRY_MS);
    return () => clearTimeout(t);
  }, [waiting]);
  const view = tileView(state, sfwOn, tile.thumb, revealed, verdict);
  const { admitted, release } = useThumbSlot(view.image && !view.hidden ? view.attempt : null);
  return {
    phase: state.phase, view, admitted,
    loaded: (img: HTMLImageElement) => {
      release?.();
      if (personKey && verdict === "unknown") setVerdict(personKey, classify(img));
    },
    fail: () => {
      release?.();
      dispatch({ type: "error" });
    },
  };
}

export function ThumbImage({ tile, view, admitted, scopeAccountId, onError, onLoad, className }: {
  tile: Pick<Tile, "kind" | "accountId" | "leakId">; view: TileView; admitted: boolean; scopeAccountId: string | null;
  onError: () => void; onLoad: (img: HTMLImageElement) => void; className?: string;
}) {
  const Icon = LEAK_KIND_ICON[tile.kind];
  if (!view.image || (!admitted && !view.hidden)) {
    return (
      <span data-thumb="placeholder" className={cn("absolute inset-0 grid place-items-center bg-bg-elev-2 text-muted", className)}>
        {!view.image && view.failed ? <span className="px-2 text-center text-[12px]">{PREVIEW_FAILED}</span> : <Icon aria-hidden="true" className="h-6 w-6" />}
      </span>
    );
  }
  return (
    // eslint-disable-next-line @next/next/no-img-element
    <img key={view.attempt} src={admitted ? thumbSrc(tile, scopeAccountId) : undefined} alt="Google preview" loading="eager" onError={onError}
      onLoad={(e) => onLoad(e.currentTarget)}
      className={cn("absolute inset-0 h-full w-full object-cover transition-[filter]", view.blurred && "blur-md", (view.hidden || view.checking) && "invisible", className)} />
  );
}

export function RevealAll({ on, onClick }: { on: boolean; onClick: () => void }) {
  return (
    <IfButton aria-pressed={on} onClick={onClick}>
      {on ? <EyeOff className="h-4 w-4" aria-hidden /> : <Eye className="h-4 w-4" aria-hidden />}
      {on ? "Hide all" : "Reveal all"}
    </IfButton>
  );
}

export const DOT: Record<LeakPill, string> = { live: "bg-err", cached: "bg-warn", gone: "bg-ok", listed: "bg-muted", not_checked: "bg-muted" };

function CarouselTile({ tile, revealed, sfwOn, scopeAccountId, wide, onOpen }: {
  tile: Tile; revealed: boolean; sfwOn: boolean; scopeAccountId: string | null; wide: boolean; onOpen?: (accountId: string) => void;
}) {
  const { view, admitted, loaded, fail } = useThumb(tile, sfwOn, revealed, tile.key);
  const body = (
    <>
      <ThumbImage tile={tile} view={view} admitted={admitted} scopeAccountId={scopeAccountId} onError={fail} onLoad={loaded} />
      {wide ? (
        <span className="absolute inset-x-0 bottom-0 flex flex-col items-start gap-1 bg-gradient-to-t from-black/70 to-transparent px-2 pb-2 pt-6 text-left">
          <span className="max-w-full truncate text-[12px] font-medium text-white">{tile.creator}</span>
          <span className="rounded-full bg-white/90"><Pill pill={tile.pill} /></span>
        </span>
      ) : <span aria-hidden="true" className={cn("absolute left-1.5 top-1.5 h-2 w-2 rounded-full ring-2 ring-black/40", DOT[tile.pill])} />}
      <span aria-hidden="true" className="pointer-events-none absolute inset-0 rounded-[8px] ring-2 ring-inset ring-err/80" />
    </>
  );
  const cls = cn("relative block shrink-0 overflow-hidden rounded-[8px] bg-bg-elev-2 focus-visible:outline-2 focus-visible:outline-accent",
    wide ? "h-[136px] w-[104px]" : "h-[96px] w-[72px]");
  return (
    <li data-carousel-tile={tile.leakId} className="shrink-0">
      {onOpen ? (
        <button type="button" className={cls} aria-label={`Open ${tile.creator}'s Google view: ${tile.title}`} onClick={() => onOpen(tile.accountId)}>{body}</button>
      ) : (
        <a href={tile.url} target="_blank" rel="noreferrer noopener" className={cls} aria-label={tile.title} title={tile.title}>{body}</a>
      )}
    </li>
  );
}

type Edge = "none" | "start" | "end" | "mid";

export function Carousel({ label, caption, tiles, revealedOf, sfwOn, scopeAccountId, wide = false, onOpen }: {
  label: string;
  caption: ReactNode;
  tiles: Tile[];
  revealedOf: (key: string) => boolean;
  sfwOn: boolean;
  scopeAccountId: string | null;
  wide?: boolean;
  onOpen?: (accountId: string) => void;
}) {
  const reduced = useMediaQuery("(prefers-reduced-motion: reduce)");
  const [userPaused, setPaused] = useState<boolean | null>(null);
  const paused = userPaused ?? reduced;
  const [edge, setEdge] = useState<Edge>("none");
  const list = useRef<HTMLUListElement>(null);
  const hover = useRef(false);
  const readEdge = () => {
    const el = list.current;
    if (!el) return;
    const max = el.scrollWidth - el.clientWidth;
    setEdge(max <= 1 ? "none" : el.scrollLeft <= 1 ? "start" : el.scrollLeft >= max - 1 ? "end" : "mid");
  };
  useEffect(readEdge, [tiles.length]);
  useEffect(() => {
    const el = list.current;
    if (paused || !el) return;
    let visible = true;
    const io = typeof IntersectionObserver === "undefined" ? null
      : new IntersectionObserver(([e]) => { visible = e.isIntersecting; });
    io?.observe(el);
    let d: Drift = { x: el.scrollLeft, dir: 1, holdUntil: performance.now() + 2500 };
    let last = performance.now();
    let raf = requestAnimationFrame(function tick(now) {
      const dt = now - last;
      last = now;
      if (visible && !hover.current && document.visibilityState !== "hidden") {
        d = driftStep(d, el.scrollWidth - el.clientWidth, dt, now);
        el.scrollLeft = d.x;
      } else d = { ...d, x: el.scrollLeft };
      raf = requestAnimationFrame(tick);
    });
    return () => { cancelAnimationFrame(raf); io?.disconnect(); };
  }, [paused]);
  const stop = () => setPaused(true);
  const page = (dir: 1 | -1) => {
    stop();
    const el = list.current;
    el?.scrollBy?.({ left: dir * el.clientWidth * 0.8, behavior: "smooth" });
  };
  const nav = "absolute top-1/2 z-10 grid h-[34px] w-[34px] -translate-y-1/2 place-items-center rounded-full border border-border bg-bg-elev-1 text-fg shadow-md disabled:hidden [@media(hover:none)]:hidden";
  return (
    <div>
      <div className="mb-3 flex items-center justify-between gap-3">
        <p className="min-w-0 text-[14px] text-fg-dim">{caption}</p>
        <button type="button" onClick={() => setPaused(!paused)} aria-pressed={paused} aria-label={paused ? "Play carousel" : "Pause carousel"}
          className="grid h-7 w-7 shrink-0 place-items-center rounded-full border border-border text-fg-dim hover:text-fg">
          {paused ? <Play className="h-3.5 w-3.5" aria-hidden /> : <Pause className="h-3.5 w-3.5" aria-hidden />}
        </button>
      </div>
      <div className="relative" onMouseEnter={() => { hover.current = true; }} onMouseLeave={() => { hover.current = false; }}>
        <ul ref={list} aria-label={label} onScroll={readEdge} onPointerDown={stop} onWheel={stop} onKeyDown={stop} onFocus={stop}
          className="flex gap-2 overflow-x-auto py-0.5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden" style={{ touchAction: "pan-x pan-y" }}>
          {tiles.map((t) => (
            <CarouselTile key={`${t.key}:${sfwOn}`} tile={t} revealed={revealedOf(t.key)} sfwOn={sfwOn} scopeAccountId={scopeAccountId} wide={wide} onOpen={onOpen} />
          ))}
        </ul>
        {edge !== "none" && (
          <>
            <button type="button" aria-label="Scroll left" className={cn(nav, "-left-2.5")} disabled={edge === "start"} onClick={() => page(-1)}>
              <ChevronLeft className="h-4 w-4" aria-hidden />
            </button>
            <button type="button" aria-label="Scroll right" className={cn(nav, "-right-2.5")} disabled={edge === "end"} onClick={() => page(1)}>
              <ChevronRight className="h-4 w-4" aria-hidden />
            </button>
          </>
        )}
      </div>
    </div>
  );
}

export const STRIP_TITLE = "Google Images today";

export function PreviewStrip({ accountId, names, onOpen, fallback }: {
  accountId: string | null;
  names: Record<string, string>;
  onOpen: (accountId: string) => void;
  fallback?: ReactNode;
}) {
  const qc = useQueryClient();
  const [sfwOn] = useSfw();
  const [state, dispatch] = useGoogleState("", sfwOn);
  const strip = useQuery({
    queryKey: leakKeys.strip(accountId),
    queryFn: () => leakRead<LeakPage>(qc, "/admin/leaks/all?preview=1", accountId),
  });
  const verdict = useVerdicts();
  const tiles = stripTiles(strip.data?.leaks ?? [], names, new Date(), viewerZone(), verdict);
  const status = pageStatus(strip.data ? [strip.data] : undefined, strip);
  if (!tiles.length && (status === "ready" || status === "pending")) return fallback;
  const note = status === "unavailable" ? <p role="status" className="mt-3 text-[14px] text-muted">Google previews unavailable.</p>
    : status === "stale" ? <p role="status" className="mt-3 text-[13px] text-muted">{STALE_COPY}</p> : null;
  if (!tiles.length) {
    return (
      <>
        {fallback}
        <IfCard aria-label={STRIP_TITLE} title={STRIP_TITLE} className="max-md:px-4">{note}</IfCard>
      </>
    );
  }
  return (
    <IfCard aria-label={STRIP_TITLE} title={STRIP_TITLE} className="max-md:px-4"
      extra={
        <span className="flex items-center gap-3">
          <span className="text-[13px] text-muted max-sm:hidden">{stripLine(tiles)}</span>
          {!sfwOn && <RevealAll on={state.all} onClick={() => dispatch({ type: "revealAll" })} />}
        </span>
      }>
      {note}
      <div className="mt-3">
        <Carousel key={accountId ?? "all"} label={`${STRIP_TITLE} tiles`} wide tiles={tiles} sfwOn={sfwOn} scopeAccountId={accountId} onOpen={onOpen}
          revealedOf={(k) => isRevealed(state, k)}
          caption="What Google Images shows for your Creators today. Tap one to open their Google view." />
      </div>
    </IfCard>
  );
}

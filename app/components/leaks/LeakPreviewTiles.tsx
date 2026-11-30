"use client";

import { useEffect, useLayoutEffect, useMemo, useReducer, useRef, useState, useSyncExternalStore, type ReactNode, type Ref } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, Eye, EyeOff, Pause, Play } from "lucide-react";

import { IfButton, ifButtonClass, IfCard, IfModal } from "@/components/ui/infloww";
import { useBlurMode } from "@/hooks/useBlurMode";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import { cn } from "@/lib/utils";

import { driftStep, googleReducer, googleStart, isRevealed, stripLine, type Drift } from "./leakGoogle";
import { leakKeys } from "./leakKeys";
import { LEAK_KIND_ICON, Pill } from "./LeakList";
import { classify, clearExhausted, exhaustedSnapshot, setExhausted, setVerdict, subscribeVerdicts, verdictOf, verdictSnapshot, type Verdict } from "./leakPerson";
import {
  createThumbQueue, PREVIEW_FAILED, RETRY_MS, stepTile, stripTiles, thumbSrc, TILE_START, tileLabel, tileReducer, tileView, type Tile,
  type TileView, visibleStripTiles,
} from "./leakPreview";
import { LAND, shownLine, usePump } from "./leakPump";
import { pageStatus, STALE_COPY } from "./leakTable";
import { leakRead } from "./leakRead";
import { viewerZone, type LeakPage, type LeakPill } from "./leakView";

export function useGoogleState(query: string) {
  const [blur] = useBlurMode();
  const [state, dispatch] = useReducer(googleReducer, query, (q) => googleStart(q, blur));
  if (state.blur !== blur || state.seed !== query) dispatch({ type: "sync", query, blur });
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

const useVerdictSnapshot = () => useSyncExternalStore(subscribeVerdicts, verdictSnapshot, verdictSnapshot);

export const useVerdicts = () => verdictOf(useVerdictSnapshot());

function useVerdict(key: string | null, fallback: Verdict): Verdict {
  const read = () => (key ? verdictSnapshot().get(key) ?? "unknown" : fallback);
  return useSyncExternalStore(subscribeVerdicts, read, read);
}

export function useThumb(tile: Pick<Tile, "thumb">, revealed: boolean, personKey: string | null = null, retryAt?: number) {
  const [state, dispatch] = useReducer(tileReducer, TILE_START);
  const verdict = useVerdict(personKey, "person");
  const waiting = state.phase === "waiting";
  useEffect(() => {
    if (retryAt) dispatch({ type: "refresh" });
  }, [retryAt]);
  useEffect(() => {
    if (!waiting) return;
    const t = setTimeout(() => dispatch({ type: "retry" }), RETRY_MS);
    return () => clearTimeout(t);
  }, [waiting]);
  useEffect(() => {
    if (personKey && state.phase === "failed") setExhausted(personKey, true);
  }, [personKey, state.phase]);
  const view = tileView(state, tile.thumb, revealed, verdict);
  const { admitted, release } = useThumbSlot(view.image && !view.hidden ? view.attempt : null);
  return {
    phase: state.phase, view, admitted,
    loaded: (img: HTMLImageElement) => {
      release?.();
      if (!personKey) return;
      if (verdict === "unknown") setVerdict(personKey, classify(img));
      setExhausted(personKey, false);
    },
    fail: () => {
      release?.();
      dispatch({ type: "error" });
    },
  };
}

export function ThumbImage({ tile, view, admitted, scopeAccountId, onError, onLoad, className }: {
  tile: Pick<Tile, "kind" | "accountId" | "leakId" | "vertical">; view: TileView; admitted: boolean; scopeAccountId: string | null;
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
    <img key={view.attempt} src={admitted ? thumbSrc(tile, scopeAccountId) : undefined} alt={tile.vertical === "site" ? "Leak site image" : "Google preview"} loading="eager" onError={onError}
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

export function FlipButton({ view, title, onFlip, className, ref, large }: {
  view: { pressed: boolean; label: string }; title: string; onFlip: () => void; className?: string; ref?: Ref<HTMLButtonElement>; large?: boolean;
}) {
  return (
    <button ref={ref} type="button" aria-pressed={view.pressed} aria-label={`${view.label} preview: ${title}`} onClick={onFlip}
      className={cn("absolute inline-flex items-center gap-1.5 bg-black/60 text-white hover:bg-black/75",
        large ? "h-[30px] rounded-[15px] px-3 text-[13px]" : "h-[26px] rounded-[13px] px-2.5 text-[12px]", className)}>
      {view.pressed ? <EyeOff className="h-3.5 w-3.5" aria-hidden /> : <Eye className="h-3.5 w-3.5" aria-hidden />}
      {view.label}
    </button>
  );
}

export const DOT: Record<LeakPill, string> = { live: "bg-err", cached: "bg-warn", gone: "bg-ok", listed: "bg-muted", not_checked: "bg-muted" };

function CarouselTile({ tile, revealed, scopeAccountId, wide, onPop, retryAt }: {
  tile: Tile; revealed: boolean; scopeAccountId: string | null; wide: boolean; retryAt?: number; onPop: (tile: Tile) => void;
}) {
  const { view, admitted, loaded, fail } = useThumb(tile, revealed, tile.key, retryAt);
  const body = (
    <>
      <ThumbImage tile={tile} view={view} admitted={admitted} scopeAccountId={scopeAccountId} onError={fail} onLoad={loaded} />
      {wide ? (
        <span className="absolute inset-x-0 bottom-0 flex flex-col items-start gap-1 bg-gradient-to-t from-black/70 to-transparent px-2 pb-2 pt-6 text-left">
          <span className="max-w-full truncate text-[12px] font-medium text-white">{tile.creator}</span>
          <span className="rounded-full bg-white/90"><Pill pill={tile.pill} title={tile.pillTip} /></span>
        </span>
      ) : <span aria-hidden="true" className={cn("absolute left-1.5 top-1.5 h-2 w-2 rounded-full ring-2 ring-black/40", DOT[tile.pill])} />}
      <span aria-hidden="true" className="pointer-events-none absolute inset-0 rounded-[8px] ring-2 ring-inset ring-err/80" />
    </>
  );
  const cls = cn("relative block shrink-0 overflow-hidden rounded-[8px] bg-bg-elev-2 focus-visible:outline-2 focus-visible:outline-accent",
    wide ? "h-[136px] w-[104px]" : "h-[96px] w-[72px]");
  return (
    <li data-carousel-tile={tile.leakId} className={cn("shrink-0", LAND)}>
      <button type="button" className={cls} aria-label={`View larger: ${tile.title}`} title={tile.title} onClick={() => onPop(tile)}>{body}</button>
    </li>
  );
}

function PopPhoto({ tile, revealed, scopeAccountId, onFlip, retryAt }: {
  tile: Tile; revealed: boolean; scopeAccountId: string | null; retryAt?: number; onFlip: () => void;
}) {
  const { view, admitted, loaded, fail } = useThumb(tile, revealed, tile.key, retryAt);
  return (
    <>
      <ThumbImage tile={tile} view={view} admitted={admitted} scopeAccountId={scopeAccountId} onError={fail} onLoad={loaded}
        className={cn("object-contain", view.image && view.blurred && "blur-2xl")} />
      {view.image && <FlipButton view={view} title={tile.title} onFlip={onFlip} className="bottom-2 right-2" large />}
    </>
  );
}

function TilePopout({ tile, at, count, revealed, scopeAccountId, onFlip, onStep, onClose, onOpen, retryAt }: {
  tile: Tile; at: number; count: number; revealed: boolean; scopeAccountId: string | null; retryAt?: number;
  onFlip: () => void; onStep: (dir: 1 | -1) => void; onClose: () => void; onOpen?: (accountId: string) => void;
}) {
  const step = useRef(onStep);
  useEffect(() => {
    step.current = onStep;
  });
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
      e.preventDefault();
      step.current(e.key === "ArrowLeft" ? -1 : 1);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);
  const name = tile.creator ?? tile.site;
  const arrow = "absolute top-1/2 grid h-9 w-9 -translate-y-1/2 place-items-center rounded-full bg-black/60 text-white hover:bg-black/75";
  return (
    <IfModal title={name} width={600} onClose={onClose} maskClosable
      footer={
        <>
          {onOpen && (
            <IfButton className="max-w-full max-sm:w-full" onClick={() => { onClose(); onOpen(tile.accountId); }}>
              <span className="truncate">Open {name}&apos;s Google view</span>
            </IfButton>
          )}
          <a href={tile.url} target="_blank" rel="noopener noreferrer" className={ifButtonClass("primary", "md", "max-sm:w-full")}>Open page</a>
        </>
      }>
      <div className="relative h-[min(60dvh,440px)] w-full overflow-hidden rounded-[8px] bg-bg-elev-2">
        <PopPhoto key={tile.key} retryAt={retryAt} tile={tile} revealed={revealed} scopeAccountId={scopeAccountId} onFlip={onFlip} />
        {count > 1 && (
          <>
            <button type="button" aria-label="Previous photo" className={cn(arrow, "left-2")} onClick={() => onStep(-1)}>
              <ChevronLeft className="h-5 w-5" aria-hidden />
            </button>
            <button type="button" aria-label="Next photo" className={cn(arrow, "right-2")} onClick={() => onStep(1)}>
              <ChevronRight className="h-5 w-5" aria-hidden />
            </button>
          </>
        )}
      </div>
      <div className="mt-3 flex min-w-0 items-center gap-2">
        <Pill pill={tile.pill} title={tile.pillTip} />
        <span className="min-w-0 truncate text-[13px] text-fg-dim">{tile.site}</span>
        {count > 1 && at >= 0 && <span className="ml-auto shrink-0 text-[12px] text-muted">{at + 1} / {count}</span>}
      </div>
      <p className="mt-2 [overflow-wrap:anywhere]">{tile.title}</p>
      <p className="mt-1 text-[12px] text-muted">{tileLabel(tile)}</p>
    </IfModal>
  );
}

type Edge = "none" | "start" | "end" | "mid";

export function Carousel({ label, caption, tiles, source = tiles, revealedOf, scopeAccountId, wide = false, onOpen, onFlip, retryAt }: {
  label: string;
  caption: ReactNode;
  tiles: Tile[];
  source?: Tile[];
  retryAt?: number;
  revealedOf: (key: string) => boolean;
  scopeAccountId: string | null;
  wide?: boolean;
  onOpen?: (accountId: string) => void;
  onFlip: (key: string) => void;
}) {
  const [popKey, setPopKey] = useState<string | null>(null);
  const popAt = tiles.findIndex((t) => t.key === popKey);
  const popped = tiles[popAt] ?? source.find((t) => t.key === popKey);
  if (popKey !== null && !popped) setPopKey(null);
  const reduced = useMediaQuery("(prefers-reduced-motion: reduce)");
  const [userPaused, setPaused] = useState<boolean | null>(null);
  const paused = userPaused ?? reduced;
  const shown = usePump(tiles.length, reduced);
  const [edge, setEdge] = useState<Edge>("none");
  const list = useRef<HTMLUListElement>(null);
  const hover = useRef(false);
  const readEdge = () => {
    const el = list.current;
    if (!el) return;
    const max = el.scrollWidth - el.clientWidth;
    setEdge(max <= 1 ? "none" : el.scrollLeft <= 1 ? "start" : el.scrollLeft >= max - 1 ? "end" : "mid");
  };
  useEffect(readEdge, [shown]);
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
        <span role="status" className="ml-auto shrink-0 text-[12px] tabular-nums text-muted">{shownLine(shown)}</span>
        <button type="button" onClick={() => setPaused(!paused)} aria-pressed={paused} aria-label={paused ? "Play carousel" : "Pause carousel"}
          className="grid h-7 w-7 shrink-0 place-items-center rounded-full border border-border text-fg-dim hover:text-fg">
          {paused ? <Play className="h-3.5 w-3.5" aria-hidden /> : <Pause className="h-3.5 w-3.5" aria-hidden />}
        </button>
      </div>
      <div className="relative" onMouseEnter={() => { hover.current = true; }} onMouseLeave={() => { hover.current = false; }}>
        <ul ref={list} aria-label={label} onScroll={readEdge} onPointerDown={stop} onWheel={stop} onKeyDown={stop} onFocus={stop}
          className="flex gap-2 overflow-x-auto py-0.5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden" style={{ touchAction: "pan-x pan-y" }}>
          {tiles.slice(0, shown).map((t) => (
            <CarouselTile key={t.key} retryAt={retryAt} tile={t} revealed={revealedOf(t.key)} scopeAccountId={scopeAccountId} wide={wide} onPop={(tile) => setPopKey(tile.key)} />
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
      {popped && (
        <TilePopout retryAt={retryAt} tile={popped} at={popAt} count={tiles.length} revealed={revealedOf(popped.key)} scopeAccountId={scopeAccountId}
          onFlip={() => onFlip(popped.key)} onStep={(dir) => setPopKey(stepTile(tiles, popped.key, dir)?.key ?? null)} onClose={() => setPopKey(null)} onOpen={onOpen} />
      )}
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
  const [state, dispatch] = useGoogleState("");
  const strip = useQuery({
    queryKey: leakKeys.strip(accountId),
    queryFn: () => leakRead<LeakPage>(qc, "/admin/leaks/all?preview=1", accountId),
  });
  const verdicts = useVerdictSnapshot();
  const exhausted = useSyncExternalStore(subscribeVerdicts, exhaustedSnapshot, exhaustedSnapshot);
  const [frozen, setFrozen] = useState({ data: strip.data, verdicts });
  if (frozen.data !== strip.data) setFrozen({ data: strip.data, verdicts });
  useLayoutEffect(() => {
    clearExhausted((strip.data?.leaks ?? []).map((row) => `${row.account_id}:${row.leak_id}`));
  }, [strip.data, strip.dataUpdatedAt]);
  const ordered = useMemo(
    () => stripTiles(frozen.data?.leaks ?? [], names, new Date(), viewerZone(), verdictOf(frozen.verdicts)),
    [frozen, names],
  );
  const tiles = visibleStripTiles(ordered, verdictOf(verdicts), exhausted);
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
          <RevealAll on={state.all} onClick={() => dispatch({ type: "revealAll" })} />
        </span>
      }>
      {note}
      <div className="mt-3">
        <Carousel label={`${STRIP_TITLE} tiles`} wide tiles={tiles} source={ordered} retryAt={strip.dataUpdatedAt} scopeAccountId={accountId} onOpen={onOpen}
          revealedOf={(k) => isRevealed(state, k)} onFlip={(key) => dispatch({ type: "flip", key })}
          caption="What Google Images shows for your Creators today. Tap one to see it larger." />
      </div>
    </IfCard>
  );
}

import { topScripts } from "./chatterFacts";
import { onIdle } from "./idle";
import REGISTRY from "./perfKinds.json";
import { SLOW_MS, slowName } from "./perfSignals";

type Meta = Record<string, unknown>;
type Observer = "input" | "frame" | "scroll";
export type ObserverKind = Observer | "capture.selfoff";
type Item = { kind: ObserverKind; ts: number; meta: Meta; target?: Node | null; frame?: EventEntry; actor: string | null };
export type EventEntry = PerformanceEntry & {
  interactionId?: number;
  target?: Node | null;
  blockingDuration?: number;
  processingStart?: number;
  processingEnd?: number;
  renderStart?: number;
  styleAndLayoutStart?: number;
  firstUIEventTimestamp?: number;
};

export interface ObserverDeps {
  sink: (kind: ObserverKind, meta: Meta, ts: number) => void;
  onEvent?: (entries: EventEntry[], fallbackTarget?: (e: EventEntry) => Node | null) => void;
  fgNow: () => number;
  now: () => number;
  actor?: () => string | null;
  clock?: () => number;
  kindOk?: (kind: string) => boolean;
  route?: () => string | undefined;
  tabAgeS?: () => number | undefined;
}

export interface ObserverStats { eventTiming: boolean; loaf: boolean; handlerMs: number }

const FRAME_MS = 50;
const GAP_MS = 50;
const SCROLL_IDLE_MS = 150;
const FLUSH_TIMEOUT_MS = 2000;
const HANDLER_MAX_MS = 4;
const GUARD_WINDOW_S = 60;
const GUARD_MS = GUARD_WINDOW_S * 1000 / 100;
const SCROLL_OPTS = { capture: true, passive: true } as const;
const LAST_TARGET_TTL_MS = 5_000;
const PRESS_MAX_MS = 1_000;
const INTERACTIVE_SEL = "[data-track],[role],button,a[href],input,textarea,select,label,dialog";

export const CAPPED_KINDS: ReadonlySet<string> = new Set<ObserverKind>(["input", "frame", "scroll"]);

const KINDS: Record<string, Record<string, unknown> | undefined> = REGISTRY.kinds;
const NAMES = new Set((KINDS.input?.name as string[] | undefined) ?? []);

export function inputName(target: Node | null): string {
  const el = target instanceof Element ? target : target?.parentElement ?? null;
  if (!el) return "";
  const track = el.closest("[data-track]")?.getAttribute("data-track");
  if (track && !track.startsWith("role:") && NAMES.has(track)) return track;
  const name = `role:${slowName(el) || el.tagName.toLowerCase()}`;
  return NAMES.has(name) ? name : "";
}

export function rollingCap(max: number, windowMs: number): (now: number) => boolean {
  const kept: number[] = [];
  return (now) => {
    while (kept.length > 0 && now - kept[0] >= windowMs) kept.shift();
    if (kept.length >= max) return false;
    kept.push(now);
    return true;
  };
}

function supports(type: string): boolean {
  return typeof PerformanceObserver === "function" && Boolean(PerformanceObserver.supportedEntryTypes?.includes(type));
}

const round = (ms: number) => Math.round(ms * 10) / 10;

export function createObservers(deps: ObserverDeps) {
  const clock = deps.clock ?? (() => performance.now());
  const kindOk = deps.kindOk ?? (() => true);
  const queue: Item[] = [];
  const observers: PerformanceObserver[] = [];
  let eventObserver: PerformanceObserver | null = null;
  let cancelFlush: (() => void) | null = null;
  let running = false;
  let off = false;
  let handlerMs = 0;
  const spent: [number, number][] = [];
  let lastId = 0;
  let scrollAt = -Infinity;
  let lastFrame: number | null = null;
  let raf: number | null = null;
  let lastTarget: Node | null = null;
  let lastTargetAt = -Infinity;
  let lastTargetTs = -Infinity;
  let trackingTarget = false;

  const onInputTarget = (e: Event) => {
    const raw = e.target instanceof Node ? e.target : null;
    const el = raw instanceof Element ? raw : raw?.parentElement ?? null;
    lastTarget = el ? (el.closest(INTERACTIVE_SEL) ?? el) : raw;
    lastTargetAt = deps.now();
    lastTargetTs = e.timeStamp;
  };

  const fallbackTarget = (entry: EventEntry): Node | null => {
    const lag = typeof entry.startTime === "number" ? entry.startTime - lastTargetTs : NaN;
    return lastTarget && lag >= -1 && lag <= PRESS_MAX_MS ? lastTarget : null;
  };

  function emit(kind: ObserverKind, meta: Meta, target?: Node | null, frame?: EventEntry): void {
    queue.push({ kind, ts: deps.now(), meta, target, frame, actor: deps.actor?.() ?? null });
    cancelFlush ??= onIdle(flush, FLUSH_TIMEOUT_MS);
  }

  function flush(): void {
    cancelFlush?.();
    cancelFlush = null;
    const actor = deps.actor?.() ?? null;
    const wasOff = off;
    for (const it of queue.splice(0)) {
      if (it.actor !== actor) continue;
      if (!wasOff && off && it.kind !== "capture.selfoff") continue;
      const t0 = clock();
      const name = it.kind === "input" ? inputName(it.target ?? null) : "";
      const frameMeta = it.kind === "frame" && it.frame ? topScripts(it.frame) : null;
      const meta = frameMeta ? { ...it.meta, ...frameMeta } : name ? { name, ...it.meta } : it.meta;
      deps.sink(it.kind, meta, it.ts);
      if (it.kind !== "capture.selfoff") guard(it.kind, clock() - t0);
    }
    if (lastTarget && deps.now() - lastTargetAt > LAST_TARGET_TTL_MS) lastTarget = null;
  }

  function guard(observer: Observer, ms: number): void {
    handlerMs += ms;
    if (off) return;
    const sec = Math.floor(deps.fgNow() / 1000);
    while (spent.length > 0 && spent[0][0] <= sec - GUARD_WINDOW_S) spent.shift();
    const last = spent[spent.length - 1];
    if (last?.[0] === sec) last[1] += ms;
    else spent.push([sec, ms]);
    const winMs = spent.reduce((n, [, m]) => n + m, 0);
    if (ms <= HANDLER_MAX_MS && winMs <= GUARD_MS) return;
    off = true;
    disconnect(true);
    emit("capture.selfoff", { observer, handlerMs: round(ms), fgPct: round(winMs / GUARD_MS) });
  }

  function timed(observer: Observer, fn: () => void, always = false): void {
    if (off && !always) return;
    const t0 = clock();
    try { fn(); } finally { guard(observer, clock() - t0); }
  }

  function onEvents(es: EventEntry[]): void {
    timed("input", () => {
      deps.onEvent?.(es, fallbackTarget);
      if (!off && kindOk("input")) onInput(es);
    }, true);
  }

  function observe(type: string, onEntries: (es: EventEntry[]) => void, init: object = {}): PerformanceObserver | null {
    try {
      const po = new PerformanceObserver((list) => onEntries(list.getEntries() as EventEntry[]));
      po.observe({ type, ...init } as PerformanceObserverInit);
      observers.push(po);
      return po;
    } catch {
      return null;
    }
  }

  function contextMeta(): Meta {
    const out: Meta = {};
    const r = deps.route?.();
    if (r) out.route = r;
    const age = deps.tabAgeS?.();
    if (typeof age === "number" && Number.isFinite(age) && age >= 0) out.tabAgeS = age;
    return out;
  }

  function onInput(es: EventEntry[]): void {
    const origin = typeof performance !== "undefined" ? (performance as Performance & { timeOrigin?: number }).timeOrigin : undefined;
    for (const e of es) {
      const id = e.interactionId ?? 0;
      if (e.duration < SLOW_MS || id <= 0 || id === lastId) continue;
      lastId = id;
      const meta: Meta = { durationMs: e.duration, ...contextMeta() };
      if (typeof e.startTime === "number" && Number.isFinite(e.startTime) && e.startTime >= 0) {
        if (typeof e.processingStart === "number" && e.processingStart >= e.startTime) {
          meta.inputMs = round(e.processingStart - e.startTime);
          if (typeof e.processingEnd === "number" && e.processingEnd >= e.processingStart) {
            meta.procMs = round(e.processingEnd - e.processingStart);
          }
        }
        if (typeof origin === "number" && e.startTime > 0) meta.startMs = Math.round(origin + e.startTime);
      }
      emit("input", meta, e.target ?? fallbackTarget(e));
    }
  }

  function onFrames(es: EventEntry[]): void {
    timed("frame", () => {
      for (const e of es) {
        const blocking = e.blockingDuration ?? 0;
        if (blocking >= FRAME_MS) emit("frame", { blockingMs: blocking, durationMs: e.duration, ...contextMeta() }, undefined, e);
      }
    });
  }

  function resetScroll(): void {
    if (raf !== null && typeof cancelAnimationFrame === "function") cancelAnimationFrame(raf);
    raf = null;
    lastFrame = null;
    scrollAt = -Infinity;
  }

  const onVisibility = () => {
    if (document.visibilityState === "hidden") resetScroll();
  };

  const onScroll = () => timed("scroll", () => {
    scrollAt = performance.now();
    raf ??= requestAnimationFrame(onFrame);
  });

  const onFrame = (t: number) => timed("scroll", () => {
    raf = null;
    if (t - scrollAt >= SCROLL_IDLE_MS) {
      lastFrame = null;
      return;
    }
    if (lastFrame !== null && t - lastFrame > GAP_MS) emit("scroll", { gapMs: round(t - lastFrame), ...contextMeta() });
    lastFrame = t;
    raf = requestAnimationFrame(onFrame);
  });

  function start(): void {
    if (running) return;
    running = true;
    if ((deps.onEvent || (!off && kindOk("input"))) && supports("event")) {
      eventObserver = observe("event", onEvents, { durationThreshold: SLOW_MS, buffered: true });
      if (eventObserver && !trackingTarget && typeof window !== "undefined") {
        trackingTarget = true;
        window.addEventListener("pointerdown", onInputTarget, SCROLL_OPTS);
        window.addEventListener("keydown", onInputTarget, SCROLL_OPTS);
      }
    }
    if (off) return;
    if (kindOk("frame") && supports("long-animation-frame")) observe("long-animation-frame", onFrames);
    if (kindOk("scroll") && typeof window !== "undefined" && typeof requestAnimationFrame === "function") {
      window.addEventListener("scroll", onScroll, SCROLL_OPTS);
      document.addEventListener("visibilitychange", onVisibility, SCROLL_OPTS);
    }
  }

  function disconnect(keepEvents: boolean): void {
    const keep = keepEvents && deps.onEvent ? eventObserver : null;
    for (const po of observers.splice(0)) {
      if (po === keep) observers.push(po);
      else try { po.disconnect(); } catch { }
    }
    if (!keep) {
      eventObserver = null;
      if (trackingTarget && typeof window !== "undefined") {
        trackingTarget = false;
        window.removeEventListener("pointerdown", onInputTarget, SCROLL_OPTS);
        window.removeEventListener("keydown", onInputTarget, SCROLL_OPTS);
      }
      lastTarget = null;
    }
    if (typeof window !== "undefined") {
      window.removeEventListener("scroll", onScroll, SCROLL_OPTS);
      document.removeEventListener("visibilitychange", onVisibility, SCROLL_OPTS);
    }
    resetScroll();
  }

  function stop(): void {
    running = false;
    disconnect(false);
  }

  function takeRecords(): void {
    let es: EventEntry[] = [];
    try { es = (eventObserver?.takeRecords() ?? []) as EventEntry[]; } catch { }
    if (es.length > 0) onEvents(es);
  }

  function stats(): ObserverStats {
    return { eventTiming: supports("event"), loaf: supports("long-animation-frame"), handlerMs: round(handlerMs) };
  }

  return { start, stop, flush, stats, takeRecords };
}

import { onIdle, onUserInput, USER_INPUT_EVENTS } from "@/lib/idle";
import type { LazyModule } from "@/lib/lazyModule";

export const INITIAL_SETTLE_MS = 400;
export const NETWORK_SETTLE_MS = 250;
export const INPUT_QUIET_MS = 1000;
export const STEP_GAP_MS = 120;
export const ROUTE_SETTLE_MS = 350;
export const IDLE_TIMEOUT_MS = 1200;
export const STEP_IDLE_TIMEOUT_MS = 400;
export const TASK_TIMEOUT_MS = 30_000;
const BUSY_RECHECK_MS = 1500;

const INTERRUPT_EVENTS = [...USER_INPUT_EVENTS.filter((e) => e !== "pointermove"), "scroll"] as const;

type NetworkConnection = EventTarget & {
  saveData?: boolean;
  effectiveType?: string;
};

export interface IdlePreloadTask {
  key: string;
  priority?: number;
  settleMs?: number;
  run: () => void | Promise<unknown>;
}

const FULL_PREFETCH = { kind: "full" as never };

export function prefetchRouteFull(router: { prefetch?: (href: string, options?: { kind: never }) => void } | null | undefined, href: string): void {
  try {
    router?.prefetch?.(href, FULL_PREFETCH);
  } catch {
  }
}

export interface IdlePreloadDeps {
  now?: () => number;
  onIdle?: (cb: () => void, timeout: number) => () => void;
  onUserInput?: (cb: () => void, events?: readonly string[]) => () => void;
  isConstrained?: () => boolean;
  isHidden?: () => boolean;
  isEnabled?: () => boolean;
  isDocumentLoaded?: () => boolean;
  onDocumentLoad?: (cb: () => void) => () => void;
  onFrame?: (cb: () => void) => () => void;
  onVisibilityChange?: (cb: () => void) => () => void;
  onConnectionChange?: (cb: () => void) => () => void;
}

export interface IdlePreloadScheduler {
  enqueue: (tasks: readonly IdlePreloadTask[]) => () => void;
  setNetworkBusy: (probe: () => boolean) => () => void;
  poke: () => void;
  hasPending: () => boolean;
  hasAttempted: (key: string) => boolean;
  reset: () => void;
}

function readConnection(): NetworkConnection | undefined {
  if (typeof navigator === "undefined") return undefined;
  return (navigator as Navigator & { connection?: NetworkConnection }).connection;
}

export function isConstrainedConnection(
  conn: { saveData?: boolean; effectiveType?: string } | null | undefined = readConnection(),
): boolean {
  if (!conn) return false;
  return conn.saveData === true || conn.effectiveType === "2g" || conn.effectiveType === "slow-2g";
}

export function isIdlePreloadEnabled(): boolean {
  return process.env.NEXT_PUBLIC_IDLE_PRELOAD !== "0";
}

const chunkIds = new WeakMap<object, string>();
let nextChunkId = 0;

export function chunkKey(mod: Pick<LazyModule<unknown>, "preload">, name?: string): string {
  if (name) return `chunk:${name}`;
  let id = chunkIds.get(mod);
  if (!id) {
    id = `chunk:#${++nextChunkId}`;
    chunkIds.set(mod, id);
  }
  return id;
}

export function chunkPreloadTask(
  mod: Pick<LazyModule<unknown>, "preload">,
  opts?: { key?: string; priority?: number },
): IdlePreloadTask {
  return {
    key: chunkKey(mod, opts?.key),
    priority: opts?.priority ?? 2,
    run: () => mod.preload(),
  };
}

export function routePreloadTask(
  prefetch: (href: string) => void,
  href: string,
  priority = 2,
): IdlePreloadTask {
  return {
    key: `route:${href}`,
    priority,
    settleMs: ROUTE_SETTLE_MS,
    run: () => {
      try {
        prefetch(href);
      } catch {
      }
    },
  };
}

function defaultOnFrame(cb: () => void): () => void {
  if (typeof requestAnimationFrame === "function") {
    const id = requestAnimationFrame(cb);
    return () => cancelAnimationFrame(id);
  }
  const t = setTimeout(cb, 0);
  return () => clearTimeout(t);
}

export function createIdlePreloadScheduler(deps: IdlePreloadDeps = {}): IdlePreloadScheduler {
  const now = deps.now ?? (() => Date.now());
  const scheduleIdle = deps.onIdle ?? onIdle;
  const listenInput = deps.onUserInput ?? onUserInput;
  const isConstrained = deps.isConstrained ?? (() => isConstrainedConnection());
  const isHidden = deps.isHidden ?? (() => typeof document !== "undefined" && document.visibilityState === "hidden");
  const isEnabled = deps.isEnabled ?? isIdlePreloadEnabled;
  const isDocLoaded = deps.isDocumentLoaded ?? (() => typeof document === "undefined" || document.readyState === "complete");
  const onDocLoad = deps.onDocumentLoad ?? ((cb) => {
    if (typeof window === "undefined") return () => {};
    const h = () => cb();
    window.addEventListener("load", h, { once: true });
    return () => window.removeEventListener("load", h);
  });
  const onFrame = deps.onFrame ?? defaultOnFrame;
  const onVis = deps.onVisibilityChange ?? ((cb) => {
    if (typeof document === "undefined") return () => {};
    document.addEventListener("visibilitychange", cb);
    return () => document.removeEventListener("visibilitychange", cb);
  });
  const onConn = deps.onConnectionChange ?? ((cb) => {
    const conn = readConnection();
    if (!conn?.addEventListener) return () => {};
    conn.addEventListener("change", cb);
    return () => conn.removeEventListener?.("change", cb);
  });

  const attempted = new Set<string>();
  const pending = new Map<string, { task: IdlePreloadTask; order: number; owners: Set<symbol> }>();
  let seq = 0;
  let running = false;
  let painted = false;
  let paintBooting = false;
  let firstDispatched = false;
  let wasBusy = false;
  let quietUntil = 0;
  let networkBusy: () => boolean = () => false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let cancelIdle: (() => void) | undefined;
  let cancelPaint: (() => void) | undefined;
  let unlisten: (() => void) | undefined;
  let generation = 0;

  const disarm = () => {
    if (timer !== undefined) {
      clearTimeout(timer);
      timer = undefined;
    }
    if (cancelIdle) {
      cancelIdle();
      cancelIdle = undefined;
    }
  };

  const pickNext = () => {
    let best: { task: IdlePreloadTask; order: number; owners: Set<symbol> } | undefined;
    for (const entry of pending.values()) {
      if (!best) {
        best = entry;
        continue;
      }
      const pA = entry.task.priority ?? 2;
      const pB = best.task.priority ?? 2;
      if (pA < pB || (pA === pB && entry.order < best.order)) {
        best = entry;
      }
    }
    return best;
  };

  const ensureListeners = () => {
    if (unlisten || typeof window === "undefined") return;
    const stopInput = listenInput(() => {
      quietUntil = Math.max(quietUntil, now() + INPUT_QUIET_MS);
      if (!running && pending.size > 0) schedule();
    }, INTERRUPT_EVENTS);
    const stopVis = onVis(() => {
      if (isHidden()) disarm();
      else if (!running && pending.size > 0) schedule();
    });
    const stopConn = onConn(() => {
      if (isConstrained()) disarm();
      else if (!running && pending.size > 0) schedule();
    });
    unlisten = () => {
      stopInput();
      stopVis();
      stopConn();
    };
  };

  const ensurePainted = () => {
    if (painted || paintBooting) return;
    paintBooting = true;
    const gen = generation;
    let stopLoad: (() => void) | undefined;
    let stopFrame1: (() => void) | undefined;
    let stopFrame2: (() => void) | undefined;
    const startFrames = () => {
      stopFrame1 = onFrame(() => {
        stopFrame1 = undefined;
        stopFrame2 = onFrame(() => {
          stopFrame2 = undefined;
          if (gen !== generation) return;
          painted = true;
          paintBooting = false;
          cancelPaint = undefined;
          quietUntil = Math.max(quietUntil, now() + INITIAL_SETTLE_MS);
          schedule();
        });
      });
    };
    if (isDocLoaded()) {
      startFrames();
    } else {
      stopLoad = onDocLoad(() => {
        stopLoad = undefined;
        if (gen !== generation) return;
        startFrames();
      });
    }
    cancelPaint = () => {
      stopLoad?.();
      stopFrame1?.();
      stopFrame2?.();
      paintBooting = false;
    };
  };

  const runNext = async () => {
    const gen = generation;
    if (running || pending.size === 0 || !isEnabled() || isConstrained() || isHidden()) return;
    if (networkBusy() || now() < quietUntil) {
      schedule();
      return;
    }
    const entry = pickNext();
    if (!entry) return;
    pending.delete(entry.task.key);
    attempted.add(entry.task.key);
    running = true;
    firstDispatched = true;
    let stopWait: (() => void) | undefined;
    try {
      await Promise.race([
        entry.task.run(),
        new Promise<void>((done) => {
          const t = setTimeout(done, TASK_TIMEOUT_MS);
          stopWait = () => clearTimeout(t);
        }),
      ]);
    } catch {
    }
    stopWait?.();
    if (gen !== generation) return;
    running = false;
    const gap = entry.task.settleMs ?? STEP_GAP_MS;
    quietUntil = Math.max(quietUntil, now() + gap);
    if (pending.size > 0) schedule();
  };

  const schedule = () => {
    disarm();
    if (running || pending.size === 0 || !isEnabled() || isConstrained() || isHidden()) return;
    if (!painted) {
      ensurePainted();
      return;
    }
    if (networkBusy()) {
      wasBusy = true;
      timer = setTimeout(() => {
        timer = undefined;
        schedule();
      }, BUSY_RECHECK_MS);
      return;
    }
    if (wasBusy) {
      wasBusy = false;
      quietUntil = Math.max(quietUntil, now() + NETWORK_SETTLE_MS);
    }
    const wait = quietUntil - now();
    if (wait > 0) {
      timer = setTimeout(() => {
        timer = undefined;
        schedule();
      }, wait);
      return;
    }
    const timeout = firstDispatched ? STEP_IDLE_TIMEOUT_MS : IDLE_TIMEOUT_MS;
    cancelIdle = scheduleIdle(() => {
      cancelIdle = undefined;
      void runNext();
    }, timeout);
  };

  return {
    enqueue(tasks) {
      if (typeof window === "undefined" || tasks.length === 0) return () => {};
      const owner = Symbol();
      let added = false;
      for (const task of tasks) {
        if (attempted.has(task.key)) continue;
        const existing = pending.get(task.key);
        if (existing) {
          existing.owners.add(owner);
          if ((task.priority ?? 2) < (existing.task.priority ?? 2)) {
            existing.task = task;
          }
        } else {
          pending.set(task.key, { task, order: ++seq, owners: new Set([owner]) });
        }
        added = true;
      }
      if (added) {
        ensureListeners();
        schedule();
      }
      return () => {
        for (const task of tasks) {
          const entry = pending.get(task.key);
          if (!entry) continue;
          entry.owners.delete(owner);
          if (entry.owners.size === 0) pending.delete(task.key);
        }
        if (pending.size === 0) disarm();
      };
    },
    setNetworkBusy(probe) {
      networkBusy = probe;
      return () => {
        if (networkBusy === probe) networkBusy = () => false;
      };
    },
    poke() {
      if (wasBusy && !running && pending.size > 0) schedule();
    },
    hasPending() {
      return pending.size > 0;
    },
    hasAttempted(key) {
      return attempted.has(key);
    },
    reset() {
      generation += 1;
      disarm();
      cancelPaint?.();
      cancelPaint = undefined;
      unlisten?.();
      unlisten = undefined;
      attempted.clear();
      pending.clear();
      seq = 0;
      running = false;
      painted = false;
      paintBooting = false;
      firstDispatched = false;
      wasBusy = false;
      quietUntil = 0;
      networkBusy = () => false;
    },
  };
}

export const idlePreloader = createIdlePreloadScheduler();

export function enqueueIdlePreload(tasks: readonly IdlePreloadTask[]): () => void {
  return idlePreloader.enqueue(tasks);
}

export function enqueueIdleChunks(
  chunks: readonly Pick<LazyModule<unknown>, "preload">[],
  priority = 2,
): () => void {
  return idlePreloader.enqueue(chunks.map((c) => chunkPreloadTask(c, { priority })));
}

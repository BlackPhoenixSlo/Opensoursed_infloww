import { notifyManager } from "@tanstack/react-query";

const preTasks = new Set<() => void>();
let notifyQueue: Array<() => void> = [];
const storeQueue = new Set<() => void>();
let installCount = 0;
let rafId: number | null = null;
let timerId: ReturnType<typeof setTimeout> | null = null;
let flushing = false;
let visCleanup: (() => void) | null = null;

function canUseRaf(): boolean {
  return typeof requestAnimationFrame === "function"
    && (typeof document === "undefined" || document.visibilityState !== "hidden");
}

function arm(): void {
  if (rafId !== null || timerId !== null) return;
  if (canUseRaf()) {
    rafId = requestAnimationFrame(drainFrame);
    timerId = setTimeout(drainFrame, 100);
  } else {
    timerId = setTimeout(drainFrame, 0);
  }
}

function drainFrame(): void {
  if (rafId !== null) {
    cancelAnimationFrame(rafId);
    rafId = null;
  }
  if (timerId !== null) {
    clearTimeout(timerId);
    timerId = null;
  }
  if (flushing) return;
  flushing = true;
  try {
    if (preTasks.size > 0) {
      const tasks = [...preTasks];
      preTasks.clear();
      for (const task of tasks) {
        try { task(); } catch (err) { console.error("[frameNotify] pre-task error", err); }
      }
    }
    let guard = 0;
    while ((notifyQueue.length > 0 || storeQueue.size > 0) && guard < 8) {
      guard += 1;
      if (notifyQueue.length > 0) {
        const batch = notifyQueue;
        notifyQueue = [];
        for (const fn of batch) {
          try { fn(); } catch (err) { console.error("[frameNotify] notify error", err); }
        }
      }
      if (storeQueue.size > 0) {
        const stores = [...storeQueue];
        storeQueue.clear();
        for (const fn of stores) {
          try { fn(); } catch (err) { console.error("[frameNotify] store error", err); }
        }
      }
    }
  } finally {
    flushing = false;
    if (preTasks.size > 0 || notifyQueue.length > 0 || storeQueue.size > 0) arm();
  }
}

function scheduleNotify(cb: () => void): void {
  notifyQueue.push(cb);
  if (!flushing) arm();
}

export function scheduleFrameTask(fn: () => void): () => void {
  if (installCount > 0) {
    preTasks.add(fn);
    arm();
    return () => { preTasks.delete(fn); };
  }
  const id = requestAnimationFrame(fn);
  return () => cancelAnimationFrame(id);
}

export function scheduleStoreNotify(fn: () => void): void {
  if (installCount > 0) {
    storeQueue.add(fn);
    if (!flushing) arm();
    return;
  }
  fn();
}

export function scheduleDeferredNotify(fn: () => void): void {
  if (installCount > 0) {
    storeQueue.add(fn);
    if (!flushing) arm();
    return;
  }
  queueMicrotask(fn);
}

export function installFrameNotify(): () => void {
  installCount += 1;
  if (installCount === 1) {
    notifyManager.setScheduler(scheduleNotify);
    if (typeof document !== "undefined") {
      const onVis = () => {
        if (document.visibilityState === "hidden" && rafId !== null) {
          cancelAnimationFrame(rafId);
          rafId = null;
          if (timerId !== null) clearTimeout(timerId);
          timerId = setTimeout(drainFrame, 0);
        }
      };
      document.addEventListener("visibilitychange", onVis);
      visCleanup = () => document.removeEventListener("visibilitychange", onVis);
    }
  }
  let active = true;
  return () => {
    if (!active) return;
    active = false;
    installCount = Math.max(0, installCount - 1);
    if (installCount === 0) {
      visCleanup?.();
      visCleanup = null;
      if (rafId !== null && typeof cancelAnimationFrame === "function") {
        cancelAnimationFrame(rafId);
      }
      rafId = null;
      if (timerId !== null) {
        clearTimeout(timerId);
        timerId = null;
      }
      if (preTasks.size > 0 || notifyQueue.length > 0 || storeQueue.size > 0) timerId = setTimeout(drainFrame, 0);
      notifyManager.setScheduler((cb) => { setTimeout(cb, 0); });
    }
  };
}

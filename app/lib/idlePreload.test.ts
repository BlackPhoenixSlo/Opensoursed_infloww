import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { lazyModule } from "@/lib/lazyModule";
import {
  chunkPreloadTask,
  createIdlePreloadScheduler,
  IDLE_TIMEOUT_MS,
  INITIAL_SETTLE_MS,
  INPUT_QUIET_MS,
  isConstrainedConnection,
  NETWORK_SETTLE_MS,
  routePreloadTask,
  STEP_GAP_MS,
  STEP_IDLE_TIMEOUT_MS,
  TASK_TIMEOUT_MS,
} from "./idlePreload";

function createHarness(opts?: {
  constrained?: boolean;
  hidden?: boolean;
  enabled?: boolean;
  loaded?: boolean;
}) {
  let constrained = opts?.constrained ?? false;
  let hidden = opts?.hidden ?? false;
  let enabled = opts?.enabled ?? true;
  let loaded = opts?.loaded ?? true;
  const inputCbs: (() => void)[] = [];
  const loadCbs: (() => void)[] = [];
  const visCbs: (() => void)[] = [];
  const connCbs: (() => void)[] = [];

  const scheduler = createIdlePreloadScheduler({
    isConstrained: () => constrained,
    isHidden: () => hidden,
    isEnabled: () => enabled,
    isDocumentLoaded: () => loaded,
    onDocumentLoad: (cb) => {
      loadCbs.push(cb);
      return () => {};
    },
    onFrame: (cb) => {
      const t = setTimeout(cb, 16);
      return () => clearTimeout(t);
    },
    onIdle: (cb, timeout) => {
      const t = setTimeout(cb, timeout);
      return () => clearTimeout(t);
    },
    onUserInput: (cb) => {
      inputCbs.push(cb);
      return () => {};
    },
    onVisibilityChange: (cb) => {
      visCbs.push(cb);
      return () => {};
    },
    onConnectionChange: (cb) => {
      connCbs.push(cb);
      return () => {};
    },
  });

  return {
    scheduler,
    setConstrained(v: boolean) {
      constrained = v;
      connCbs.forEach((cb) => cb());
    },
    setHidden(v: boolean) {
      hidden = v;
      visCbs.forEach((cb) => cb());
    },
    setEnabled(v: boolean) {
      enabled = v;
    },
    fireLoad() {
      loaded = true;
      loadCbs.splice(0).forEach((cb) => cb());
    },
    fireInput() {
      inputCbs.forEach((cb) => cb());
    },
  };
}

describe("isConstrainedConnection", () => {
  it("skips saveData, 2g, and slow-2g; allows 4g, 3g, and unknown", () => {
    expect(isConstrainedConnection(null)).toBe(false);
    expect(isConstrainedConnection(undefined)).toBe(false);
    expect(isConstrainedConnection({ effectiveType: "4g", saveData: false })).toBe(false);
    expect(isConstrainedConnection({ effectiveType: "3g", saveData: false })).toBe(false);
    expect(isConstrainedConnection({ effectiveType: "4g", saveData: true })).toBe(true);
    expect(isConstrainedConnection({ effectiveType: "2g", saveData: false })).toBe(true);
    expect(isConstrainedConnection({ effectiveType: "slow-2g", saveData: false })).toBe(true);
  });
});

describe("createIdlePreloadScheduler", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("waits for document load, two paint frames, initial settle, and idle before starting", async () => {
    const h = createHarness({ loaded: false });
    const run = vi.fn(() => Promise.resolve());
    h.scheduler.enqueue([{ key: "a", run }]);

    await vi.advanceTimersByTimeAsync(10_000);
    expect(run).not.toHaveBeenCalled();

    h.fireLoad();
    await vi.advanceTimersByTimeAsync(32 + INITIAL_SETTLE_MS - 10);
    expect(run).not.toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(10 + IDLE_TIMEOUT_MS);
    expect(run).toHaveBeenCalledTimes(1);
  });

  it("loads chunks strictly one at a time, respecting priority and FIFO order", async () => {
    const h = createHarness();
    const order: string[] = [];
    let resolveFirst!: () => void;
    const first = new Promise<void>((r) => { resolveFirst = r; });

    h.scheduler.enqueue([
      { key: "low", priority: 3, run: () => { order.push("low"); } },
      { key: "p1-a", priority: 1, run: () => { order.push("p1-a"); return first; } },
      { key: "p1-b", priority: 1, run: () => { order.push("p1-b"); } },
      { key: "p2", priority: 2, run: () => { order.push("p2"); } },
    ]);

    await vi.advanceTimersByTimeAsync(32 + INITIAL_SETTLE_MS + IDLE_TIMEOUT_MS);
    expect(order).toEqual(["p1-a"]);

    await vi.advanceTimersByTimeAsync(5000);
    expect(order).toEqual(["p1-a"]);

    resolveFirst();
    await Promise.resolve();
    await vi.advanceTimersByTimeAsync(STEP_GAP_MS - 10);
    expect(order).toEqual(["p1-a"]);

    await vi.advanceTimersByTimeAsync(10 + STEP_IDLE_TIMEOUT_MS);
    expect(order).toEqual(["p1-a", "p1-b"]);

    await vi.advanceTimersByTimeAsync(STEP_GAP_MS + STEP_IDLE_TIMEOUT_MS);
    expect(order).toEqual(["p1-a", "p1-b", "p2"]);

    await vi.advanceTimersByTimeAsync(STEP_GAP_MS + STEP_IDLE_TIMEOUT_MS);
    expect(order).toEqual(["p1-a", "p1-b", "p2", "low"]);
  });

  it("runs each key at most once per session", async () => {
    const h = createHarness();
    const run = vi.fn();
    h.scheduler.enqueue([{ key: "once", run }]);
    await vi.advanceTimersByTimeAsync(32 + INITIAL_SETTLE_MS + IDLE_TIMEOUT_MS);
    expect(run).toHaveBeenCalledTimes(1);

    h.scheduler.enqueue([{ key: "once", run }]);
    await vi.advanceTimersByTimeAsync(5000);
    expect(run).toHaveBeenCalledTimes(1);
    expect(h.scheduler.hasAttempted("once")).toBe(true);
  });

  it("skips on constrained connections and resumes when upgraded", async () => {
    const h = createHarness({ constrained: true });
    const run = vi.fn();
    h.scheduler.enqueue([{ key: "a", run }]);
    await vi.advanceTimersByTimeAsync(10_000);
    expect(run).not.toHaveBeenCalled();

    h.setConstrained(false);
    await vi.advanceTimersByTimeAsync(32 + INITIAL_SETTLE_MS + IDLE_TIMEOUT_MS);
    expect(run).toHaveBeenCalledTimes(1);
  });

  it("yields on user interaction and waits INPUT_QUIET_MS before resuming", async () => {
    const h = createHarness();
    const run = vi.fn();
    h.scheduler.enqueue([{ key: "a", run }]);

    await vi.advanceTimersByTimeAsync(32 + INITIAL_SETTLE_MS + IDLE_TIMEOUT_MS - 50);
    expect(run).not.toHaveBeenCalled();

    h.fireInput();
    await vi.advanceTimersByTimeAsync(INPUT_QUIET_MS - 50);
    expect(run).not.toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(50 + IDLE_TIMEOUT_MS);
    expect(run).toHaveBeenCalledTimes(1);
  });

  it("yields while network is busy and resumes after NETWORK_SETTLE_MS once settled", async () => {
    const h = createHarness();
    let busy = true;
    h.scheduler.setNetworkBusy(() => busy);
    const run = vi.fn();
    h.scheduler.enqueue([{ key: "a", run }]);

    await vi.advanceTimersByTimeAsync(5000);
    expect(run).not.toHaveBeenCalled();

    busy = false;
    h.scheduler.poke();
    await vi.advanceTimersByTimeAsync(NETWORK_SETTLE_MS - 10);
    expect(run).not.toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(10 + IDLE_TIMEOUT_MS);
    expect(run).toHaveBeenCalledTimes(1);
  });

  it("pokes while a task waits for idle do not push it back", async () => {
    const h = createHarness();
    const run = vi.fn();
    h.scheduler.enqueue([{ key: "a", run }]);
    const pokes = setInterval(() => h.scheduler.poke(), 100);
    await vi.advanceTimersByTimeAsync(32 + INITIAL_SETTLE_MS + IDLE_TIMEOUT_MS);
    clearInterval(pokes);
    expect(run).toHaveBeenCalledTimes(1);
  });

  it("pauses when tab is hidden and resumes when visible", async () => {
    const h = createHarness({ hidden: true });
    const run = vi.fn();
    h.scheduler.enqueue([{ key: "a", run }]);
    await vi.advanceTimersByTimeAsync(10_000);
    expect(run).not.toHaveBeenCalled();

    h.setHidden(false);
    await vi.advanceTimersByTimeAsync(32 + INITIAL_SETTLE_MS + IDLE_TIMEOUT_MS);
    expect(run).toHaveBeenCalledTimes(1);
  });

  it("a task that never settles stops holding the queue after TASK_TIMEOUT_MS", async () => {
    const h = createHarness();
    const nextRun = vi.fn();
    h.scheduler.enqueue([
      { key: "hung", priority: 1, run: () => new Promise(() => {}) },
      { key: "next", priority: 2, run: nextRun },
    ]);
    await vi.advanceTimersByTimeAsync(32 + INITIAL_SETTLE_MS + IDLE_TIMEOUT_MS);
    await vi.advanceTimersByTimeAsync(STEP_GAP_MS + STEP_IDLE_TIMEOUT_MS);
    expect(nextRun).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(TASK_TIMEOUT_MS + STEP_GAP_MS + STEP_IDLE_TIMEOUT_MS);
    expect(nextRun).toHaveBeenCalledTimes(1);
  });

  it("swallows chunk load failures without unhandled rejections and allows explicit retry later", async () => {
    const h = createHarness();
    const load = vi.fn()
      .mockRejectedValueOnce(new Error("ChunkLoadError"))
      .mockResolvedValueOnce({ ok: true });
    const mod = lazyModule(load);
    const nextRun = vi.fn();
    const onUnhandled = vi.fn();
    process.on("unhandledRejection", onUnhandled);
    try {
      h.scheduler.enqueue([
        chunkPreloadTask(mod, { key: "bad", priority: 1 }),
        { key: "next", priority: 2, run: nextRun },
      ]);
      await vi.advanceTimersByTimeAsync(32 + INITIAL_SETTLE_MS + IDLE_TIMEOUT_MS);
      await vi.advanceTimersByTimeAsync(STEP_GAP_MS + STEP_IDLE_TIMEOUT_MS);
      expect(onUnhandled).not.toHaveBeenCalled();
      expect(load).toHaveBeenCalledTimes(1);
      expect(nextRun).toHaveBeenCalledTimes(1);
      expect(mod.current).toBeUndefined();

      await expect(mod.preload()).resolves.toEqual({ ok: true });
      expect(load).toHaveBeenCalledTimes(2);
    } finally {
      process.off("unhandledRejection", onUnhandled);
    }
  });

  it("cancels unstarted tasks on cleanup without marking them attempted, keeping shared keys alive", async () => {
    const h = createHarness();
    const runA = vi.fn();
    const runB = vi.fn();
    const cancel1 = h.scheduler.enqueue([
      { key: "a", run: runA },
      { key: "shared", run: runB },
    ]);
    const cancel2 = h.scheduler.enqueue([{ key: "shared", run: runB }]);

    cancel1();
    await vi.advanceTimersByTimeAsync(32 + INITIAL_SETTLE_MS + IDLE_TIMEOUT_MS);
    expect(runA).not.toHaveBeenCalled();
    expect(runB).toHaveBeenCalledTimes(1);
    expect(h.scheduler.hasAttempted("a")).toBe(false);

    cancel2();
    h.scheduler.enqueue([{ key: "a", run: runA }]);
    await vi.advanceTimersByTimeAsync(STEP_GAP_MS + STEP_IDLE_TIMEOUT_MS);
    expect(runA).toHaveBeenCalledTimes(1);
  });

  it("handles throwing route prefetch quietly", async () => {
    const h = createHarness();
    const prefetch = vi.fn(() => { throw new Error("boom"); });
    const after = vi.fn();
    h.scheduler.enqueue([
      routePreloadTask(prefetch, "/messages-pro", 1),
      { key: "after", priority: 2, run: after },
    ]);
    await vi.advanceTimersByTimeAsync(32 + INITIAL_SETTLE_MS + IDLE_TIMEOUT_MS);
    await vi.advanceTimersByTimeAsync(500 + STEP_IDLE_TIMEOUT_MS);
    expect(prefetch).toHaveBeenCalledWith("/messages-pro");
    expect(after).toHaveBeenCalledTimes(1);
  });
});

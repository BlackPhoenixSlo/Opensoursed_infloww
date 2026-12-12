import { act, render, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const CHUNK_GONE = "Failed to fetch dynamically imported module";

async function kit() {
  const nc = await import("./noClickModule");
  const { lazyModule } = await import("./lazyModule");
  const { perfSnapshot } = await import("./perfLog");
  const { useDeployNotice } = await import("./deployNotice");
  const misses = () => perfSnapshot().filter((e) => e.kind === "chunk.miss").map((e) => e.meta?.module);
  const banner = () => renderHook(useDeployNotice).result.current.phase;
  return { nc, lazyModule, misses, banner };
}

describe("a module that shows with no click", () => {
  const rejections: unknown[] = [];
  const onRej = (e: unknown) => rejections.push(e);
  beforeEach(() => {
    vi.resetModules();
    vi.useFakeTimers();
    rejections.length = 0;
    process.on("unhandledRejection", onRej);
  });
  afterEach(() => {
    process.off("unhandledRejection", onRej);
    vi.useRealTimers();
  });

  it("a failed load records one chunk.miss row per module per document, raises the reload banner, never rejects", async () => {
    const { nc, lazyModule, misses, banner } = await kit();
    const gone = lazyModule(() => Promise.reject(new Error(CHUNK_GONE)));
    expect(await nc.loadNoClick(gone, "os_notify")).toBeUndefined();
    expect(await nc.loadNoClick(gone, "os_notify")).toBeUndefined();
    expect(await nc.loadNoClick(lazyModule(() => Promise.reject(new Error(CHUNK_GONE))), "alert_sounds")).toBeUndefined();
    await vi.advanceTimersByTimeAsync(10);
    expect(misses()).toEqual(["os_notify", "alert_sounds"]);
    expect(banner()).toBe("done");
    expect(rejections).toEqual([]);
  });

  it("the hook loads at idle after the first paint, not during render", async () => {
    const { nc, lazyModule } = await kit();
    let loads = 0;
    const m = lazyModule(() => { loads++; return Promise.resolve({ ok: true }); });
    function Probe() {
      nc.useNoClickModule(m, "idle_overlay", false);
      return null;
    }
    render(<Probe />);
    expect(loads).toBe(0);
    await act(async () => { await vi.advanceTimersByTimeAsync(nc.NO_CLICK_IDLE_MS); });
    expect(loads).toBe(1);
  });

  it("the hook skips the idle load while warm is off", async () => {
    const { nc, lazyModule } = await kit();
    let loads = 0;
    const m = lazyModule(() => { loads++; return Promise.resolve({ ok: true }); });
    renderHook(() => nc.useNoClickModule(m, "trial_expired", false, false));
    await act(async () => { await vi.advanceTimersByTimeAsync(nc.NO_CLICK_IDLE_MS * 2); });
    expect(loads).toBe(0);
  });

  it("the hook's failed load records the miss and returns no module", async () => {
    const { nc, lazyModule, misses, banner } = await kit();
    const gone = lazyModule<{ ok: boolean }>(() => Promise.reject(new Error(CHUNK_GONE)));
    const { result } = renderHook(() => nc.useNoClickModule(gone, "creator_flow", true));
    await act(async () => { await vi.advanceTimersByTimeAsync(nc.NO_CLICK_IDLE_MS); });
    expect(result.current).toBeUndefined();
    expect(misses()).toEqual(["creator_flow"]);
    expect(banner()).toBe("done");
    expect(rejections).toEqual([]);
  });

  it("an idle warm-up that fails records the miss row but raises no banner; the module's own load still can", async () => {
    const { nc, lazyModule, misses, banner } = await kit();
    let tries = 0;
    const flaky = lazyModule<{ ok: boolean }>(() => { tries++; return Promise.reject(new Error(CHUNK_GONE)); });
    const { rerender } = renderHook(({ want }) => nc.useNoClickModule(flaky, "idle_overlay", want), { initialProps: { want: false } });
    await act(async () => { await vi.advanceTimersByTimeAsync(nc.NO_CLICK_IDLE_MS); });
    expect(tries).toBe(1);
    expect(misses()).toEqual(["idle_overlay"]);
    expect(banner()).toBe("idle");
    rerender({ want: true });
    await act(async () => { await vi.advanceTimersByTimeAsync(10); });
    expect(tries).toBe(2);
    expect(misses()).toEqual(["idle_overlay"]);
    expect(banner()).toBe("done");
    expect(rejections).toEqual([]);
  });
});

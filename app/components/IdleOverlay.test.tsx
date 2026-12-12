import { act, render, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({ idle: false, loads: 0 }));

vi.mock("@/hooks/useIdleMode", () => ({ useIdleMode: () => h.idle }));
vi.mock("./IdleOverlayModal", () => {
  h.loads++;
  return { IdleOverlayModal: () => <div data-testid="idle-modal" /> };
});

async function mount() {
  const { IdleOverlay } = await import("./IdleOverlay");
  return render(<IdleOverlay />);
}

describe("IdleOverlay after a deploy", () => {
  beforeEach(() => {
    vi.resetModules();
    vi.useFakeTimers();
    Object.assign(h, { idle: false, loads: 0 });
  });
  afterEach(() => vi.useRealTimers());

  it("loads its chunk while the tab is still on its own build, long before the 10 min idle", async () => {
    await mount();
    expect(h.loads).toBe(0);
    await act(async () => { await vi.advanceTimersByTimeAsync(1_000); });
    expect(h.loads).toBe(0);
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
    expect(h.loads).toBe(1);
  });

  it("a missing chunk records one chunk.miss row and raises the reload banner; no reload, no overlay", async () => {
    h.idle = true;
    vi.doMock("./IdleOverlayModal", () => {
      h.loads++;
      throw new Error("Failed to fetch dynamically imported module");
    });
    const rejections: unknown[] = [];
    const onRej = (e: unknown) => rejections.push(e);
    process.on("unhandledRejection", onRej);
    try {
      const { queryByTestId } = await mount();
      await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
      expect(h.loads).toBeGreaterThan(0);
      expect(queryByTestId("idle-modal")).toBeNull();
      expect(rejections).toEqual([]);
      const { perfSnapshot } = await import("@/lib/perfLog");
      const { useDeployNotice } = await import("@/lib/deployNotice");
      expect(perfSnapshot().filter((e) => e.kind === "chunk.miss").map((e) => e.meta?.module)).toEqual(["idle_overlay"]);
      expect(renderHook(useDeployNotice).result.current.phase).toBe("done");
    } finally {
      process.off("unhandledRejection", onRej);
    }
  });
});

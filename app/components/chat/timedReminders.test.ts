import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({ loads: [] as string[] }));
const CHUNK_GONE = "Failed to fetch dynamically imported module";

vi.mock("@/lib/notifSettings", () => ({
  readNotifSettings: () => ({ osPing: true, sounds: { reminder: { on: true, sound: "ding" } } }),
}));

describe("timed reminder after a deploy", () => {
  const rejections: unknown[] = [];
  const onRej = (e: unknown) => rejections.push(e);
  beforeEach(() => {
    vi.resetModules();
    vi.useFakeTimers();
    h.loads = [];
    rejections.length = 0;
    process.on("unhandledRejection", onRej);
    vi.spyOn(document, "hasFocus").mockReturnValue(false);
  });
  afterEach(() => {
    process.off("unhandledRejection", onRej);
    vi.doUnmock("@/lib/osNotify");
    vi.doUnmock("@/lib/alertSounds");
    vi.useRealTimers();
  });

  it("its ping and sound load at idle after the reminder UI's first paint, before any reminder fires", async () => {
    vi.doMock("@/lib/osNotify", () => { h.loads.push("osNotify"); return { osNotify: vi.fn() }; });
    vi.doMock("@/lib/alertSounds", () => { h.loads.push("alertSounds"); return { playAlertOnce: vi.fn() }; });
    const { useReminder } = await import("./timedReminders");
    const { NO_CLICK_IDLE_MS } = await import("@/lib/noClickModule");
    renderHook(() => useReminder("k0"));
    expect(h.loads).toEqual([]);
    await act(async () => { await vi.advanceTimersByTimeAsync(NO_CLICK_IDLE_MS); });
    expect(h.loads.sort()).toEqual(["alertSounds", "osNotify"]);
  });

  it("a missing ping or sound chunk records one chunk.miss row each and raises the reload banner; no reload", async () => {
    vi.doMock("@/lib/osNotify", () => { throw new Error(CHUNK_GONE); });
    vi.doMock("@/lib/alertSounds", () => { throw new Error(CHUNK_GONE); });
    const { clearReminder, startReminder } = await import("./timedReminders");
    const { perfSnapshot } = await import("@/lib/perfLog");
    const { useDeployNotice } = await import("@/lib/deployNotice");
    try {
      startReminder("k", 1);
      await vi.advanceTimersByTimeAsync(61_000);
      startReminder("k", 1);
      await vi.advanceTimersByTimeAsync(61_000);
      expect(perfSnapshot().filter((e) => e.kind === "chunk.miss").map((e) => e.meta?.module).sort())
        .toEqual(["alert_sounds", "os_notify"]);
      expect(renderHook(useDeployNotice).result.current.phase).toBe("done");
      expect(rejections).toEqual([]);
    } finally {
      clearReminder("k");
    }
  });
});

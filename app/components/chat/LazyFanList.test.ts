import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("./FanListPane", () => ({}));

function setDesktop(matches: boolean) {
  window.matchMedia = vi.fn().mockReturnValue({ matches }) as unknown as typeof window.matchMedia;
}

async function settle() {
  await vi.runAllTimersAsync();
  await vi.dynamicImportSettled();
}

beforeEach(() => {
  vi.resetModules();
  vi.useFakeTimers();
});
afterEach(() => vi.useRealTimers());

describe("FanListPane warm-up", () => {
  it("importing LazyFanList (e.g. via ChatHeader on Focus) loads nothing", async () => {
    setDesktop(true);
    const { fanListMod } = await import("./LazyFanList");
    await settle();
    expect(fanListMod.current).toBeUndefined();
  });

  it("desktop: warmFanList loads at once", async () => {
    setDesktop(true);
    const { fanListMod, warmFanList } = await import("./LazyFanList");
    warmFanList();
    await vi.dynamicImportSettled();
    expect(fanListMod.current).toBeDefined();
  });

  it("phone: warmFanList waits for idle, and unmount before idle cancels it", async () => {
    setDesktop(false);
    const { fanListMod, warmFanList } = await import("./LazyFanList");
    warmFanList()?.();
    await settle();
    expect(fanListMod.current).toBeUndefined();

    warmFanList();
    await vi.dynamicImportSettled();
    expect(fanListMod.current).toBeUndefined();
    await settle();
    expect(fanListMod.current).toBeDefined();
  });
});

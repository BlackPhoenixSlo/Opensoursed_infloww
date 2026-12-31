import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useTheme } from "./useTheme";

const html = document.documentElement;

beforeEach(() => {
  html.setAttribute("data-theme", "dark");
  localStorage.clear();
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

const KEY = "chatterly:theme";
function fromOtherWindow(value: string | null, key: string | null = KEY, storageArea = localStorage) {
  if (storageArea === localStorage) {
    if (value === null) localStorage.removeItem(KEY);
    else localStorage.setItem(KEY, value);
  }
  window.dispatchEvent(new StorageEvent("storage", { key, newValue: value, storageArea }));
}

describe("useTheme reads the page's theme attribute, no copy per reader", () => {
  it("two toggles before a repaint land back where they started", async () => {
    const { result } = renderHook(() => useTheme());
    const { toggle } = result.current;
    await act(async () => { toggle(); toggle(); });
    expect(result.current.theme).toBe("dark");
    expect(localStorage.getItem("chatterly:theme")).toBe("dark");
  });

  it("every reader follows a pick here and one from another window; the pick is stored for a reload", async () => {
    const bar = renderHook(() => useTheme());
    const settings = renderHook(() => useTheme());
    await act(async () => { settings.result.current.setTheme("light"); });
    expect([bar.result.current.theme, settings.result.current.theme]).toEqual(["light", "light"]);
    expect(localStorage.getItem("chatterly:theme")).toBe("light");
    await act(async () => fromOtherWindow("dark"));
    expect([bar.result.current.theme, settings.result.current.theme]).toEqual(["dark", "dark"]);
  });

  it("three readers share one observer and one storage listener, gone with the last reader and back with the next", async () => {
    const live = new Set<MutationObserver>();
    const Real = MutationObserver;
    vi.stubGlobal("MutationObserver", class extends Real {
      observe(...a: Parameters<MutationObserver["observe"]>) { if (a[1]?.attributeFilter?.includes("data-theme")) live.add(this); super.observe(...a); }
      disconnect() { live.delete(this); super.disconnect(); }
    });
    const listeners = new Set<unknown>();
    const add = window.addEventListener.bind(window), remove = window.removeEventListener.bind(window);
    vi.spyOn(window, "addEventListener").mockImplementation((...a: Parameters<typeof add>) => { if (a[0] === "storage") listeners.add(a[1]); add(...a); });
    vi.spyOn(window, "removeEventListener").mockImplementation((...a: Parameters<typeof remove>) => { if (a[0] === "storage") listeners.delete(a[1]); remove(...a); });

    const readers = [0, 1, 2].map(() => renderHook(() => useTheme()));
    expect([live.size, listeners.size]).toEqual([1, 1]);

    const set = vi.spyOn(html, "setAttribute");
    await act(async () => fromOtherWindow("light"));
    expect(set).toHaveBeenCalledTimes(1);
    expect(readers.map((r) => r.result.current.theme)).toEqual(["light", "light", "light"]);

    const reads = vi.spyOn(html, "getAttribute");
    await act(async () => fromOtherWindow("light"));
    expect(reads.mock.calls.length, "each reader told once").toBe(readers.length);
    reads.mockRestore();

    readers[0].unmount();
    expect([live.size, listeners.size]).toEqual([1, 1]);
    readers[1].unmount();
    readers[2].unmount();
    expect([live.size, listeners.size]).toEqual([0, 0]);

    const back = renderHook(() => useTheme());
    expect([live.size, listeners.size]).toEqual([1, 1]);
    await act(async () => { html.setAttribute("data-theme", "dark"); });
    expect(back.result.current.theme).toBe("dark");
  });

  it.each([["the key removed", KEY], ["everything cleared", null]])("%s in another window shows what a reload would", async (_, key) => {
    const { result } = renderHook(() => useTheme());
    await act(async () => { result.current.setTheme("light"); });
    await act(async () => fromOtherWindow(null, key));
    expect(result.current.theme).toBe("dark");
  });

  it("a sessionStorage clear changes nothing", async () => {
    const { result } = renderHook(() => useTheme());
    await act(async () => { result.current.setTheme("light"); });
    await act(async () => fromOtherWindow(null, null, sessionStorage));
    expect(result.current.theme).toBe("light");
  });
});

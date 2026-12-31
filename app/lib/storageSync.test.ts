import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, render, renderHook } from "@testing-library/react";
import { createElement } from "react";
import { renderToString } from "react-dom/server";

import { runIdentityResets } from "@/lib/identityReset";
import { createStoredFlag, dropStoredCaches, readStorage, readStored, writeStored } from "@/lib/storageSync";
import { readChatSortMode, useChatSortMode } from "@/hooks/useChatSortMode";

const KEY = "test:flag";
const EVENT = "test-flag-change";

beforeEach(() => localStorage.clear());
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("readStorage", () => {
  it.each([
    ["missing key", "k", null, null],
    ["stored value", "k", "v", "v"],
    ["null key (no employee yet)", null, "v", null],
  ] as const)("%s", (_name, key, stored, want) => {
    if (stored !== null) localStorage.setItem("k", stored);
    expect(readStorage(key)).toBe(want);
  });

  it("SSR / no window → null, without touching localStorage", () => {
    localStorage.setItem("k", "v");
    vi.stubGlobal("window", undefined);
    expect(readStorage("k")).toBeNull();
  });
});

it.each([
  ["another key changes", "test:other", "external", "pending"],
  ["another tab changes the key", "test:pending", "external", "before"],
  ["a queued event reports the original value", "test:pending", "before", "pending"],
  ["another tab clears storage", null, null, "before"],
])("%s after a failed write", (_name, eventKey, newValue, want) => {
  const key = "test:pending";
  localStorage.setItem(key, "before");
  const setItem = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new Error("QuotaExceededError");
  });
  writeStored(key, "pending", EVENT);
  expect(readStored(key)).toBe("pending");
  expect(readStored("test:other")).toBeNull();

  setItem.mockRestore();
  if (eventKey === null) localStorage.clear();
  else if (newValue !== null) localStorage.setItem(eventKey, newValue);
  window.dispatchEvent(new StorageEvent("storage", { key: eventKey, newValue }));
  localStorage.setItem(key, "before");
  expect(readStored(key)).toBe(want);
});

describe("createStoredFlag", () => {
  it.each([
    [true, "0"],
    [false, "1"],
  ] as const)("default %s: missing key reads as default; only %j flips it", (def, raw) => {
    const flag = createStoredFlag(KEY, EVENT, def);
    expect(flag.read()).toBe(def);
    localStorage.setItem(KEY, raw);
    expect(flag.read()).toBe(!def);
    localStorage.setItem(KEY, "garbage");
    expect(flag.read()).toBe(def);
  });

  it.each([
    [true, "0"],
    [false, "1"],
  ] as const)("default %s: setting !def writes %j, setting def removes the key", (def, raw) => {
    const flag = createStoredFlag(KEY, EVENT, def);
    const h = renderHook(() => flag.use());
    act(() => h.result.current[1](!def));
    expect(localStorage.getItem(KEY)).toBe(raw);
    act(() => h.result.current[1](def));
    expect(localStorage.getItem(KEY)).toBeNull();
  });

  it("SSR / no window → default from read and from the server render", () => {
    const flag = createStoredFlag(KEY, EVENT, true);
    localStorage.setItem(KEY, "0");
    expect(renderToString(createElement(() => String(flag.use()[0])))).toBe("true");
    vi.stubGlobal("window", undefined);
    expect(flag.read()).toBe(true);
  });

  it("same tab: a set from one reader re-renders every other reader", () => {
    const flag = createStoredFlag(KEY, EVENT, false);
    const a = renderHook(() => flag.use());
    const b = renderHook(() => flag.use());
    expect(b.result.current[0]).toBe(false);
    act(() => a.result.current[1](true));
    expect(a.result.current[0]).toBe(true);
    expect(b.result.current[0]).toBe(true);
  });

  it("same tab: the custom event alone makes readers re-read", () => {
    const flag = createStoredFlag(KEY, EVENT, true);
    const h = renderHook(() => flag.use());
    localStorage.setItem(KEY, "0");
    act(() => { window.dispatchEvent(new Event(EVENT)); });
    expect(h.result.current[0]).toBe(false);
  });

  it("cross-tab: a `storage` event re-reads what the other tab wrote", () => {
    const flag = createStoredFlag(KEY, EVENT, false);
    const h = renderHook(() => flag.use());
    localStorage.setItem(KEY, "1");
    act(() => { window.dispatchEvent(new StorageEvent("storage", { key: KEY })); });
    expect(h.result.current[0]).toBe(true);
    localStorage.removeItem(KEY);
    act(() => { window.dispatchEvent(new StorageEvent("storage", { key: KEY })); });
    expect(h.result.current[0]).toBe(false);
  });

  it("a write that throws still flips every same-tab reader, until another tab writes", () => {
    const flag = createStoredFlag(KEY, EVENT, false);
    const a = renderHook(() => flag.use());
    const b = renderHook(() => flag.use());
    const setItem = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("QuotaExceededError");
    });
    act(() => a.result.current[1](true));
    expect(localStorage.getItem(KEY)).toBeNull();
    expect(a.result.current[0]).toBe(true);
    expect(b.result.current[0]).toBe(true);
    expect(flag.read()).toBe(true);

    setItem.mockRestore();
    localStorage.setItem(KEY, "x");
    act(() => { window.dispatchEvent(new StorageEvent("storage", { key: KEY, newValue: "x" })); });
    expect(b.result.current[0]).toBe(false);
  });
});

it("a pick that could not be saved does not reach the next person on the tab", () => {
  const flag = createStoredFlag("test:next-person", EVENT, false);
  const h = renderHook(() => flag.use());
  const setItem = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new Error("QuotaExceededError");
  });
  act(() => h.result.current[1](true));
  expect(flag.read()).toBe(true);
  setItem.mockRestore();
  runIdentityResets();
  h.rerender();
  expect(h.result.current[0]).toBe(false);
  expect(flag.read()).toBe(false);
});

describe("useChatSortMode (createStoredValue)", () => {
  const SORT_KEY = "chatterly:chat-sort-mode";

  it.each([
    ["missing key", null, "recent"],
    ["stored mode", "hybrid", "hybrid"],
    ["stored oldest", "oldest", "oldest"],
    ["unknown value", "garbage", "recent"],
  ] as const)("%s → %s", (_name, stored, want) => {
    if (stored !== null) localStorage.setItem(SORT_KEY, stored);
    expect(readChatSortMode()).toBe(want);
  });

  it("every choice is stored, the default's too", () => {
    const h = renderHook(() => useChatSortMode());
    act(() => h.result.current[1]("spend"));
    expect(localStorage.getItem(SORT_KEY)).toBe("spend");
    act(() => h.result.current[1]("recent"));
    expect(localStorage.getItem(SORT_KEY)).toBe("recent");
    expect(h.result.current[0]).toBe("recent");
  });

  it("a write that throws still flips the clicked control", () => {
    const h = renderHook(() => useChatSortMode());
    const setItem = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("QuotaExceededError");
    });
    act(() => h.result.current[1]("spend-unread"));
    expect(localStorage.getItem(SORT_KEY)).toBeNull();
    expect(h.result.current[0]).toBe("spend-unread");
    setItem.mockRestore();
    act(() => h.result.current[1]("recent"));
  });
});

describe("many readers share one listener pair and one read", () => {
  const N = 50;

  function mountReaders(flag: ReturnType<typeof createStoredFlag>) {
    const seen: boolean[] = [];
    function Reader({ i }: { i: number }) {
      seen[i] = flag.use()[0];
      return null;
    }
    function Readers(_: { tick: number }) {
      return Array.from({ length: N }, (_, i) => createElement(Reader, { key: i, i }));
    }
    const view = render(createElement(Readers, { tick: 0 }));
    return { seen, view, rerender: (tick: number) => view.rerender(createElement(Readers, { tick })) };
  }

  it(`${N} readers attach one event listener and one storage listener, and drop both on unmount`, () => {
    const add = vi.spyOn(window, "addEventListener");
    const remove = vi.spyOn(window, "removeEventListener");
    const { view } = mountReaders(createStoredFlag(KEY, EVENT, false));
    const count = (spy: { mock: { calls: unknown[][] } }, type: string) => spy.mock.calls.filter(([t]) => t === type).length;
    expect([count(add, EVENT), count(add, "storage")]).toEqual([1, 1]);
    view.unmount();
    expect([count(remove, EVENT), count(remove, "storage")]).toEqual([1, 1]);
  });

  it(`${N} readers read localStorage at most twice to mount and never to re-render`, () => {
    const getItem = vi.spyOn(Storage.prototype, "getItem");
    const flag = createStoredFlag(KEY, EVENT, false);
    const { rerender } = mountReaders(flag);
    expect(getItem.mock.calls.length).toBeLessThanOrEqual(2);
    getItem.mockClear();
    rerender(1);
    rerender(2);
    act(() => { window.dispatchEvent(new Event("unrelated")); });
    expect(getItem).not.toHaveBeenCalled();
  });

  it("a set, the custom event and a cross-tab `storage` event each update every reader with one read", () => {
    const flag = createStoredFlag(KEY, EVENT, false);
    const { seen } = mountReaders(flag);
    const getItem = vi.spyOn(Storage.prototype, "getItem");
    act(() => flag.set(true));
    expect(seen.every(Boolean)).toBe(true);
    expect(getItem.mock.calls.filter(([k]) => k === KEY).length).toBeLessThanOrEqual(2);

    getItem.mockClear();
    localStorage.removeItem(KEY);
    act(() => { window.dispatchEvent(new StorageEvent("storage", { key: KEY })); });
    expect(seen.some(Boolean)).toBe(false);
    expect(getItem).toHaveBeenCalledTimes(1);

    localStorage.setItem(KEY, "1");
    act(() => { window.dispatchEvent(new Event(EVENT)); });
    expect(seen.every(Boolean)).toBe(true);
  });

  it("an identity wipe drops the cache of mounted readers", () => {
    const flag = createStoredFlag(KEY, EVENT, false);
    mountReaders(flag);
    localStorage.setItem(KEY, "1");
    expect(flag.read()).toBe(false);
    dropStoredCaches();
    expect(flag.read()).toBe(true);
  });
});

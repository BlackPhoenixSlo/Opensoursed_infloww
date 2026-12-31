import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { dropStoredCaches } from "@/lib/storageSync";
import { QUICK_EMOJIS } from "./emojiData";
import { LS_RECENTS_KEY, buildQuickRow, loadRecents, pushRecent, useRecents } from "./emojiRecents";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.localStorage.clear();
  window.dispatchEvent(new StorageEvent("storage", { key: null }));
  dropStoredCaches();
});

describe("loadRecents", () => {
  it.each<[string, string | null, string[]]>([
    ["nothing stored", null, []],
    ["corrupt JSON", "{not json", []],
    ["a non-array", JSON.stringify({ a: "😀" }), []],
    ["non-strings filtered", JSON.stringify(["😀", 3, null, "🔥", {}]), ["😀", "🔥"]],
  ])("%s", (_, raw, want) => {
    if (raw !== null) window.localStorage.setItem(LS_RECENTS_KEY, raw);
    expect(loadRecents()).toEqual(want);
  });

  it("caps at 24", () => {
    window.localStorage.setItem(LS_RECENTS_KEY, JSON.stringify(Array.from({ length: 30 }, (_, i) => `e${i}`)));
    expect(loadRecents()).toHaveLength(24);
  });
});

describe("pushRecent", () => {
  it("puts the pick first and dedupes it", () => {
    pushRecent("😀");
    pushRecent("🔥");
    pushRecent("😀");
    expect(loadRecents()).toEqual(["😀", "🔥"]);
  });

  it("drops the oldest past 24", () => {
    for (let i = 0; i < 30; i++) pushRecent(`e${i}`);
    const got = loadRecents();
    expect(got).toHaveLength(24);
    expect(got[0]).toBe("e29");
    expect(got[23]).toBe("e6");
  });
});

describe("useRecents", () => {
  it("a pick keeps one another tab stored whose storage event is still on its way", () => {
    renderHook(() => useRecents());
    window.localStorage.setItem(LS_RECENTS_KEY, JSON.stringify(["🔥"]));
    act(() => pushRecent("😀"));
    expect(JSON.parse(window.localStorage.getItem(LS_RECENTS_KEY)!)).toEqual(["😀", "🔥"]);
  });

  it("every open row shows a pick at once, a pick from another window too, and a reload keeps it", () => {
    const bar = renderHook(() => useRecents());
    const picker = renderHook(() => useRecents());
    act(() => pushRecent("😀"));
    expect(bar.result.current).toEqual(["😀"]);
    expect(picker.result.current).toBe(bar.result.current);
    window.localStorage.setItem(LS_RECENTS_KEY, JSON.stringify(["🔥", "😀"]));
    act(() => { window.dispatchEvent(new StorageEvent("storage", { key: LS_RECENTS_KEY })); });
    expect(bar.result.current).toEqual(["🔥", "😀"]);
    bar.unmount();
    picker.unmount();
    expect(renderHook(() => useRecents()).result.current).toEqual(["🔥", "😀"]);
  });

  it("a full disk still shows the pick in this tab", () => {
    const bar = renderHook(() => useRecents());
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("quota"); });
    act(() => pushRecent("🐶"));
    expect(bar.result.current[0]).toBe("🐶");
  });
});

describe("buildQuickRow", () => {
  it.each<[string, string[], number, string[]]>([
    ["no recents -> defaults", [], 8, [...QUICK_EMOJIS]],
    ["recents first, defaults fill without dupes", ["🔥", "🐶"], 5, ["🔥", "🐶", "❤️", "😍", "👍"]],
    ["duplicate recents collapse", ["🐶", "🐶", "🐱"], 3, ["🐶", "🐱", "❤️"]],
    ["recents beyond the slots are cut", ["a", "b", "c", "d"], 2, ["a", "b"]],
    ["0 slots", ["🐶"], 0, []],
  ])("%s", (_, recents, slots, want) => {
    expect(buildQuickRow(recents, slots)).toEqual(want);
  });
});

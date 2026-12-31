import { Profiler } from "react";
import { act, cleanup, render, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { QuickEmojiRow } from "@/components/chat/EmojiFavourites";
import { LS_RECENTS_KEY, useRecents } from "@/components/chat/emojiRecents";
import { useCaptionOverlay } from "@/components/chat/vaultAiCaption";
import { useAllModelsInclude } from "@/hooks/useAllModelsInclude";
import { LS_FAVOURITES_KEY } from "@/lib/emojiFavourites";
import { createKeyedStorage, createStoredFlag, dropStoredCaches } from "@/lib/storageSync";

beforeEach(() => {
  localStorage.clear();
  dropStoredCaches();
});

afterEach(() => {
  cleanup();
  localStorage.clear();
  dropStoredCaches();
  vi.restoreAllMocks();
});

function fireStorage(key: string | null, newValue: string | null = "1") {
  window.dispatchEvent(new StorageEvent("storage", { key, newValue, storageArea: window.localStorage }));
}

describe("cross-window storage event key filtering (NRU)", () => {
  it("does not invalidate cache or notify createStoredFlag / createKeyedStorage on unrelated keys", () => {
    const flag = createStoredFlag("nru:flag", "nru-flag-ev", false);
    const keyed = createKeyedStorage("nru-keyed-ev");
    localStorage.setItem("nru:keyed:a", "hello");

    const h1 = renderHook(() => flag.use());
    const h2 = renderHook(() => keyed.useRaw("nru:keyed:a"));
    expect(h1.result.current[0]).toBe(false);
    expect(h2.result.current).toBe("hello");

    const getItemSpy = vi.spyOn(Storage.prototype, "getItem");
    act(() => {
      for (let i = 0; i < 40; i++) fireStorage(`unrelated:key:${i}`, String(i));
    });
    expect(getItemSpy).not.toHaveBeenCalled();

    localStorage.setItem("nru:flag", "1");
    localStorage.setItem("nru:keyed:a", "world");
    act(() => {
      fireStorage("nru:flag", "1");
      fireStorage("nru:keyed:a", "world");
    });
    expect(h1.result.current[0]).toBe(true);
    expect(h2.result.current).toBe("world");
  });

  it("ignores unrelated storage keys in QuickEmojiRow, useRecents, useCaptionOverlay, and useAllModelsInclude", () => {
    let emojiRenders = 0;
    const recents = renderHook(() => useRecents());

    render(
      <Profiler id="emoji" onRender={() => { emojiRenders += 1; }}>
        <QuickEmojiRow onInsert={vi.fn()} />
      </Profiler>,
    );
    const caption = renderHook(() => useCaptionOverlay("picker"));
    const include = renderHook(() => useAllModelsInclude());
    const emojiBefore = emojiRenders;
    const excludedBefore = include.result.current.excluded;
    const getItemSpy = vi.spyOn(Storage.prototype, "getItem");

    act(() => {
      for (let i = 0; i < 40; i++) fireStorage(`chatterly:other:${i}`, "x");
    });

    expect(emojiRenders).toBe(emojiBefore);
    expect(recents.result.current).toEqual([]);
    expect(include.result.current.excluded).toBe(excludedBefore);
    expect(getItemSpy).not.toHaveBeenCalled();

    localStorage.setItem(LS_FAVOURITES_KEY, JSON.stringify(["🔥"]));
    localStorage.setItem(LS_RECENTS_KEY, JSON.stringify(["🐶"]));
    localStorage.setItem("chatterly:vault-ai-caption:picker", "1");
    localStorage.setItem("chatterly:allModelsExclude", JSON.stringify(["m1"]));
    act(() => {
      fireStorage(LS_FAVOURITES_KEY);
      fireStorage(LS_RECENTS_KEY);
      fireStorage("chatterly:vault-ai-caption:picker", "1");
      fireStorage("chatterly:allModelsExclude");
    });

    expect(emojiRenders).toBeGreaterThan(emojiBefore);
    expect(recents.result.current).toEqual(["🐶"]);
    expect(caption.result.current[0]).toBe(true);
    expect(include.result.current.excluded.has("m1")).toBe(true);
  });

  it("still broadcasts synthetic Event('storage') without key or storageArea", () => {
    const flag = createStoredFlag("chatterly:nru:synth", "nru-synth-evt", false);
    const hook = renderHook(() => flag.use());
    expect(hook.result.current[0]).toBe(false);
    localStorage.setItem("chatterly:nru:synth", "1");
    act(() => { window.dispatchEvent(new Event("storage")); });
    expect(hook.result.current[0]).toBe(true);
  });

  it("re-reads storage on mount in useAllModelsInclude and useCaptionOverlay when another window writes between render and effect", () => {
    let latestExcluded = new Set<string>();
    let latestCaption = false;
    let injected = false;
    function Reader() {
      latestExcluded = useAllModelsInclude().excluded;
      latestCaption = useCaptionOverlay("picker")[0];
      return null;
    }
    function MidRenderWriter() {
      if (!injected) {
        injected = true;
        localStorage.setItem("chatterly:allModelsExclude", JSON.stringify(["m9"]));
        localStorage.setItem("chatterly:vault-ai-caption:picker", "1");
      }
      return null;
    }
    render(<><Reader /><MidRenderWriter /></>);
    expect(latestExcluded.has("m9")).toBe(true);
    expect(latestCaption).toBe(true);
  });
});

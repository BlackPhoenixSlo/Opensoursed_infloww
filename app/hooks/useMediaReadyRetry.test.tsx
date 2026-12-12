import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { OFMedia, OFMessage } from "@/lib/relay";
import { mediaProcessing, nextRetryDelay, processingKey, RETRY_AT_MS, useMediaReadyRetry } from "./useMediaReadyRetry";

const NOW = Date.parse("2026-12-12T05:05:40Z");
const fresh = { url: null as unknown as string };
const ready = { url: "https://cdn2.onlyfans.com/files/x/0223.mp3" };

const voice = (over: Partial<OFMedia> = {}): OFMedia => ({ id: 9, type: "audio", isReady: false, files: { full: fresh }, ...over });
const msg = (over: Partial<OFMessage> = {}): OFMessage =>
  ({ id: 101, text: "", createdAt: "2026-12-12T05:05:30Z", media: [voice()], ...over }) as OFMessage;
const settled = () => msg({ media: [voice({ isReady: true, files: { full: ready } })] });

describe("mediaProcessing", () => {
  it.each<[string, OFMedia, boolean]>([
    ["isReady false", voice(), true],
    ["no url anywhere", voice({ isReady: undefined, files: null }), true],
    ["ready with url", voice({ isReady: true, files: { full: ready } }), false],
    ["url but isReady false", voice({ files: { full: ready } }), true],
    ["hasError never settles", voice({ hasError: true }), false],
    ["locked fan media", voice({ canView: false }), false],
    ["photo with thumb", { id: 1, type: "photo", files: { thumb: { url: "https://x/t.jpg" } } }, false],
  ])("%s", (_n, m, want) => expect(mediaProcessing(m)).toBe(want));
});

describe("processingKey", () => {
  it.each<[string, OFMessage[], string]>([
    ["fresh sent voice", [msg()], "101"],
    ["settled voice", [settled()], ""],
    ["optimistic row waits for receipt", [msg({ _pending: true, _tempId: -1 })], ""],
    ["optimistic row not yet reconciled", [msg({ id: -1, _tempId: -1 })], ""],
    ["send receipt keeps its _tempId", [msg({ _tempId: -1, _pending: false })], "101"],
    ["failed row", [msg({ _failed: true })], ""],
    ["older than 10 min", [msg({ createdAt: "2026-12-12T04:50:00Z" })], ""],
    ["text only", [msg({ media: [] })], ""],
    ["two waiting", [msg(), msg({ id: 102 })], "101,102"],
  ])("%s", (_n, list, want) => expect(processingKey(list, NOW)).toBe(want));
});

describe("nextRetryDelay", () => {
  it.each<[number, number | null]>([
    [0, 3_000],
    [3_000, 6_000],
    [10_000, 11_000],
    [119_000, 1_000],
    [120_000, null],
    [600_000, null],
  ])("age %i ms waits %s", (age, want) => expect(nextRetryDelay(NOW - age, NOW)).toBe(want));
});

describe("useMediaReadyRetry", () => {
  beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(NOW); });
  afterEach(() => vi.useRealTimers());

  const born = "2026-12-12T05:05:40Z";

  it("re-pulls the chat on backoff until the voice note is ready", () => {
    const refetch = vi.fn();
    const { rerender } = renderHook(({ list }) => useMediaReadyRetry("a:1", list, NOW, refetch), { initialProps: { list: [msg({ createdAt: born })] } });
    act(() => { vi.advanceTimersByTime(2_999); });
    expect(refetch).not.toHaveBeenCalled();
    act(() => { vi.advanceTimersByTime(1); });
    expect(refetch).toHaveBeenCalledTimes(1);
    act(() => { vi.advanceTimersByTime(6_000); });
    expect(refetch).toHaveBeenCalledTimes(2);
    rerender({ list: [msg({ createdAt: born, media: [voice({ isReady: true, files: { full: ready } })] })] });
    act(() => { vi.advanceTimersByTime(120_000); });
    expect(refetch).toHaveBeenCalledTimes(2);
  });

  it("gives up after the last delay", () => {
    const refetch = vi.fn();
    const list = [msg({ createdAt: born })];
    renderHook(() => useMediaReadyRetry("a:1", list, NOW, refetch));
    for (let i = 0; i < 10; i++) act(() => { vi.advanceTimersByTime(60_000); });
    expect(refetch).toHaveBeenCalledTimes(RETRY_AT_MS.length);
  });

  it("a remount or a changed waiting set past the ladder does not re-arm", () => {
    const refetch = vi.fn();
    const first = renderHook(() => useMediaReadyRetry("a:1", [msg({ createdAt: born })], NOW, refetch));
    act(() => { vi.advanceTimersByTime(130_000); });
    expect(refetch).toHaveBeenCalledTimes(RETRY_AT_MS.length);
    first.unmount();
    const later = NOW + 130_000;
    const { rerender } = renderHook(({ list }) => useMediaReadyRetry("a:1", list, later, refetch),
      { initialProps: { list: [msg({ createdAt: born })] } });
    rerender({ list: [msg({ createdAt: born }), msg({ id: 102, createdAt: born })] });
    act(() => { vi.advanceTimersByTime(120_000); });
    expect(refetch).toHaveBeenCalledTimes(RETRY_AT_MS.length);
  });

  it("a remount mid-ladder resumes at the message's age", () => {
    const refetch = vi.fn();
    vi.setSystemTime(NOW + 10_000);
    renderHook(() => useMediaReadyRetry("a:1", [msg({ createdAt: born })], NOW + 10_000, refetch));
    act(() => { vi.advanceTimersByTime(10_999); });
    expect(refetch).not.toHaveBeenCalled();
    act(() => { vi.advanceTimersByTime(1); });
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it("stops when the chat closes", () => {
    const refetch = vi.fn();
    const list = [msg()];
    const { unmount } = renderHook(() => useMediaReadyRetry("a:1", list, NOW, refetch));
    unmount();
    act(() => { vi.advanceTimersByTime(120_000); });
    expect(refetch).not.toHaveBeenCalled();
  });
});

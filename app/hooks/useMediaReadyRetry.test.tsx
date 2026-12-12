import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { OFMedia, OFMessage } from "@/lib/relay";
import { mediaProcessing, processingKey, retryDelay, RETRY_DELAYS_MS, useMediaReadyRetry } from "./useMediaReadyRetry";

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

it("backs off then stops at ~2 min", () => {
  expect(RETRY_DELAYS_MS.map((_, i) => retryDelay(i))).toEqual([3_000, 6_000, 12_000, 24_000, 30_000, 45_000]);
  expect(RETRY_DELAYS_MS.reduce((a, b) => a + b, 0)).toBe(120_000);
  expect(retryDelay(RETRY_DELAYS_MS.length)).toBeNull();
});

describe("useMediaReadyRetry", () => {
  beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(NOW); });
  afterEach(() => vi.useRealTimers());

  it("re-pulls the chat on backoff until the voice note is ready", () => {
    const refetch = vi.fn();
    const { rerender } = renderHook(({ list }) => useMediaReadyRetry("a:1", list, NOW, refetch), { initialProps: { list: [msg()] } });
    act(() => { vi.advanceTimersByTime(2_999); });
    expect(refetch).not.toHaveBeenCalled();
    act(() => { vi.advanceTimersByTime(1); });
    expect(refetch).toHaveBeenCalledTimes(1);
    act(() => { vi.advanceTimersByTime(6_000); });
    expect(refetch).toHaveBeenCalledTimes(2);
    rerender({ list: [settled()] });
    act(() => { vi.advanceTimersByTime(120_000); });
    expect(refetch).toHaveBeenCalledTimes(2);
  });

  it("gives up after the last delay", () => {
    const refetch = vi.fn();
    const list = [msg()];
    renderHook(() => useMediaReadyRetry("a:1", list, NOW, refetch));
    for (let i = 0; i < 10; i++) act(() => { vi.advanceTimersByTime(60_000); });
    expect(refetch).toHaveBeenCalledTimes(RETRY_DELAYS_MS.length);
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
